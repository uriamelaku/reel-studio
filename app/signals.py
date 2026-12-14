"""Cheap, deterministic signals. No AI calls, no cost.

- probe():        duration / size / rotation via ffprobe
- make_proxy():   small H.264 copy for analysis (what we send to Gemini)
- detect_shots(): shot boundaries (PySceneDetect)
- sample_frames():sharpness, brightness and face boxes every ~0.5s
"""
from __future__ import annotations

import json
import logging
import os
import shutil
import subprocess
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from .config import settings
from .models import FaceBox, MediaInfo, Sample, Signals

log = logging.getLogger(__name__)

PHOTO_EXT = {".jpg", ".jpeg", ".png", ".webp", ".heic", ".heif"}
PHOTO_DURATION = 3.0  # how long a photo "lasts" as a source


@lru_cache(maxsize=None)
def binary(name: str) -> str:
    """Find ffmpeg/ffprobe even when this process started before FFmpeg was added to PATH
    (common on Windows: winget installs it, but an already-open terminal or VS Code has the old PATH)."""
    found = shutil.which(name)
    if found:
        return found
    local = os.environ.get("LOCALAPPDATA", "")
    candidates = [Path(local) / "Microsoft" / "WinGet" / "Links" / f"{name}.exe"]
    candidates += sorted((Path(local) / "Microsoft" / "WinGet" / "Packages").glob(f"Gyan.FFmpeg*/*/bin/{name}.exe"))
    for c in candidates:
        if local and c.exists():
            return str(c)
    raise RuntimeError(f"{name} לא נמצא במחשב. צריך להריץ את setup.ps1, ואז לסגור ולפתוח מחדש את VS Code או את חלון ה-PowerShell")


def run(cmd: list[str]) -> str:
    cmd = [binary(cmd[0]), *cmd[1:]]
    p = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    if p.returncode != 0:
        raise RuntimeError(f"{cmd[0]} failed: {p.stderr[-800:]}")
    return p.stdout


def probe(path: Path, media_id: str) -> MediaInfo:
    if path.suffix.lower() in PHOTO_EXT:
        img = _read_photo(path)
        h, w = img.shape[:2]
        decoded = path.with_suffix(".decoded.jpg")  # HEIC etc: render from the decoded copy
        src = decoded if decoded.exists() else path
        return MediaInfo(id=media_id, path=str(src), kind="photo", duration=PHOTO_DURATION, width=w, height=h)

    data = json.loads(run([
        "ffprobe", "-v", "error", "-print_format", "json", "-show_streams", "-show_format", str(path),
    ]))
    v = next(s for s in data["streams"] if s["codec_type"] == "video")
    w, h = int(v["width"]), int(v["height"])
    rot = _rotation(v)
    if rot in (90, 270):
        w, h = h, w
    num, den = (v.get("avg_frame_rate") or "30/1").split("/")
    fps = float(num) / float(den) if float(den) else 30.0
    duration = float(data["format"].get("duration") or v.get("duration") or 0)
    has_audio = any(s["codec_type"] == "audio" for s in data["streams"])
    return MediaInfo(id=media_id, path=str(path), kind="video", duration=duration,
                     width=w, height=h, fps=fps or 30.0, has_audio=has_audio)


def _rotation(stream: dict) -> int:
    for sd in stream.get("side_data_list", []) or []:
        if "rotation" in sd:
            return abs(int(sd["rotation"])) % 360
    return abs(int(stream.get("tags", {}).get("rotate", 0))) % 360


def _read_photo(path: Path) -> np.ndarray:
    img = cv2.imread(str(path))
    if img is None:
        # HEIC etc: let ffmpeg decode it
        out = path.with_suffix(".decoded.jpg")
        run(["ffmpeg", "-y", "-v", "error", "-i", str(path), str(out)])
        img = cv2.imread(str(out))
    if img is None:
        raise ValueError(f"cannot read image {path}")
    return img


def make_proxy(info: MediaInfo, out_dir: Path) -> Path:
    """Low-res copy for analysis. Photos become a small jpg."""
    out_dir.mkdir(parents=True, exist_ok=True)
    s = settings.proxy_short_side
    if info.kind == "photo":
        out = out_dir / f"{info.id}.jpg"
        img = _read_photo(Path(info.path))
        h, w = img.shape[:2]
        k = s / min(h, w)
        if k < 1:
            img = cv2.resize(img, (round(w * k), round(h * k)), interpolation=cv2.INTER_AREA)
        cv2.imwrite(str(out), img, [cv2.IMWRITE_JPEG_QUALITY, 85])
        return out

    out = out_dir / f"{info.id}.mp4"
    scale = f"scale='if(gt(iw,ih),-2,{s})':'if(gt(iw,ih),{s},-2)'"
    cmd = ["ffmpeg", "-y", "-v", "error", "-i", info.path, "-vf", f"{scale},fps=15",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "28"]
    cmd += ["-c:a", "aac", "-b:a", "64k", "-ac", "1"] if info.has_audio else ["-an"]
    run(cmd + [str(out)])
    return out


def detect_shots(proxy: Path, duration: float) -> list[tuple[float, float]]:
    try:
        from scenedetect import ContentDetector, detect
        scenes = detect(str(proxy), ContentDetector(threshold=27.0, min_scene_len=8))
        shots = [(a.get_seconds(), b.get_seconds()) for a, b in scenes]
    except Exception as e:  # never fail the pipeline on this
        log.warning("scene detection failed: %s", e)
        shots = []
    return shots or [(0.0, duration)]


@lru_cache(maxsize=1)
def _face_detector():
    p = settings.face_model_path
    if not p.exists():
        log.info("face model not found at %s: face detection disabled", p)
        return None
    try:
        from mediapipe.tasks.python import BaseOptions, vision
        opts = vision.FaceDetectorOptions(base_options=BaseOptions(model_asset_path=str(p)),
                                          min_detection_confidence=0.5)
        return vision.FaceDetector.create_from_options(opts)
    except Exception as e:
        log.warning("face detector unavailable: %s", e)
        return None


def _faces(bgr: np.ndarray) -> list[FaceBox]:
    det = _face_detector()
    if det is None:
        return []
    import mediapipe as mp
    h, w = bgr.shape[:2]
    rgb = cv2.cvtColor(bgr, cv2.COLOR_BGR2RGB)
    res = det.detect(mp.Image(image_format=mp.ImageFormat.SRGB, data=rgb))
    out = []
    for d in res.detections:
        b = d.bounding_box
        out.append(FaceBox(x=b.origin_x / w, y=b.origin_y / h, w=b.width / w, h=b.height / h))
    return out


def _measure(bgr: np.ndarray, t: float) -> Sample:
    gray = cv2.cvtColor(bgr, cv2.COLOR_BGR2GRAY)
    return Sample(t=round(t, 2),
                  sharpness=float(cv2.Laplacian(gray, cv2.CV_64F).var()),
                  brightness=float(gray.mean()),
                  faces=_faces(bgr))


def sample_frames(info: MediaInfo, proxy: Path, every: float = 0.5) -> list[Sample]:
    if info.kind == "photo":
        return [_measure(cv2.imread(str(proxy)), 0.0)]
    cap = cv2.VideoCapture(str(proxy))
    samples, t = [], 0.0
    while t < info.duration:
        cap.set(cv2.CAP_PROP_POS_MSEC, t * 1000)
        ok, frame = cap.read()
        if not ok:
            break
        samples.append(_measure(frame, t))
        t += every
    cap.release()
    return samples


def compute_signals(info: MediaInfo, proxy: Path) -> Signals:
    shots = [(0.0, info.duration)] if info.kind == "photo" else detect_shots(proxy, info.duration)
    return Signals(media_id=info.id, shots=shots, samples=sample_frames(info, proxy),
                   faces_enabled=_face_detector() is not None)
