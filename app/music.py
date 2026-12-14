"""Music: previews of trending songs, a royalty-free library, BPM detection, and mixing a track into a video.

Two kinds of music, on purpose:
- TRENDING songs (data/trends.json) are licensed. The app only PLAYS their official 30-second preview
  (from Apple's public iTunes Search API) next to the video, so she can hear how the cut lands on the beat.
  They are never baked into a downloaded file: she adds the sound inside TikTok/Instagram.
- LIBRARY tracks (files in the music/ folder) are ones she is allowed to use (royalty-free libraries such as
  YouTube Audio Library or Pixabay Music, or her own). These can be baked into the download.
"""
from __future__ import annotations

import json
import logging
import subprocess
import threading
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Optional

import numpy as np
from pydantic import BaseModel

from .config import ROOT, settings
from .signals import binary, run

log = logging.getLogger(__name__)

LIBRARY_DIR = ROOT / "music"
AUDIO_EXT = {".mp3", ".m4a", ".wav", ".aac", ".ogg"}
_lock = threading.Lock()


# ---------- trending previews (iTunes Search API, no key needed) ----------

class Preview(BaseModel):
    url: str
    title: str
    artist: str
    artwork: str = ""


def _preview_cache() -> Path:
    return settings.cache_dir / "previews.json"


def find_preview(title: str, artist: str) -> Optional[Preview]:
    key = f"{title}|{artist}".lower()
    cache_file = _preview_cache()
    with _lock:
        cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
    if key in cache:
        return Preview.model_validate(cache[key]) if cache[key] else None
    found = None
    for country in ("IL", "US"):
        q = urllib.parse.urlencode({"term": f"{title} {artist}", "entity": "song", "limit": 5, "country": country})
        try:
            with urllib.request.urlopen(f"https://itunes.apple.com/search?{q}", timeout=8) as r:
                results = json.loads(r.read().decode("utf-8")).get("results", [])
        except Exception as e:
            log.warning("preview lookup failed for %s: %s", key, e)
            return None  # network problem: don't cache, try again next time
        hit = next((x for x in results if x.get("previewUrl")), None)
        if hit:
            found = Preview(url=hit["previewUrl"], title=hit.get("trackName", title),
                            artist=hit.get("artistName", artist), artwork=hit.get("artworkUrl100", ""))
            break
    with _lock:
        cache = json.loads(cache_file.read_text(encoding="utf-8")) if cache_file.exists() else {}
        cache[key] = found.model_dump() if found else None
        cache_file.parent.mkdir(parents=True, exist_ok=True)
        cache_file.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return found


# ---------- tempo ----------

def estimate_bpm(source: str, lo: float = 70, hi: float = 170) -> Optional[float]:
    """Rough tempo from audio (a local file or a preview URL): onset strength + autocorrelation.
    Good enough to put cuts on the beat; not a DJ tool."""
    sr, hop = 11025, 256
    try:
        p = subprocess.run([binary("ffmpeg"), "-v", "error", "-i", source, "-t", "30", "-ac", "1", "-ar", str(sr),
                            "-f", "f32le", "-"], capture_output=True, timeout=60)
    except Exception as e:
        log.warning("bpm: cannot decode %s: %s", source, e)
        return None
    x = np.frombuffer(p.stdout, dtype=np.float32)
    if x.size < sr * 4:
        return None
    n = 1024
    frames = np.lib.stride_tricks.sliding_window_view(x, n)[::hop] * np.hanning(n)
    mag = np.log1p(np.abs(np.fft.rfft(frames, axis=1)))
    flux = np.maximum(np.diff(mag, axis=0), 0).sum(axis=1)
    flux = flux - np.convolve(flux, np.ones(16) / 16, mode="same")
    flux = np.maximum(flux, 0)
    ac = np.correlate(flux, flux, mode="full")[flux.size - 1:]
    fps = sr / hop
    lags = np.arange(int(fps * 60 / hi), int(fps * 60 / lo) + 1)
    # prefer tempos near 110 a little (pop/dance), the usual way to resolve half/double ambiguity
    bpms = 60 * fps / lags
    weight = np.exp(-0.5 * (np.log2(bpms / 110) / 0.9) ** 2)
    i = int(np.argmax(ac[lags] * weight))
    lag = float(lags[i])
    if 0 < i < len(lags) - 1:  # parabolic interpolation: sub-frame precision on the peak
        a, b, c = ac[lags[i - 1]], ac[lags[i]], ac[lags[i + 1]]
        den = a - 2 * b + c
        if den:
            lag += 0.5 * (a - c) / den
    return round(float(60 * fps / lag), 1)


# ---------- royalty-free library ----------

class LibraryTrack(BaseModel):
    id: str
    title: str
    duration: float
    bpm: Optional[float] = None


def _bpm_cache() -> Path:
    return settings.cache_dir / "library_bpm.json"


def library() -> list[LibraryTrack]:
    if not LIBRARY_DIR.exists():
        return []
    cache_f = _bpm_cache()
    cache = json.loads(cache_f.read_text(encoding="utf-8")) if cache_f.exists() else {}
    tracks, changed = [], False
    for f in sorted(LIBRARY_DIR.iterdir()):
        if f.suffix.lower() not in AUDIO_EXT:
            continue
        key = f"{f.name}:{f.stat().st_size}"
        if key not in cache:
            try:
                dur = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                                 str(f)]).strip() or 0)
            except Exception:
                continue
            cache[key] = {"duration": dur, "bpm": estimate_bpm(str(f))}
            changed = True
        tracks.append(LibraryTrack(id=f.name, title=f.stem.replace("_", " "), **cache[key]))
    if changed:
        cache_f.parent.mkdir(parents=True, exist_ok=True)
        cache_f.write_text(json.dumps(cache, ensure_ascii=False), encoding="utf-8")
    return tracks


def library_file(track_id: str) -> Optional[Path]:
    f = (LIBRARY_DIR / track_id).resolve()
    if f.parent != LIBRARY_DIR.resolve() or f.suffix.lower() not in AUDIO_EXT or not f.exists():
        return None
    return f


# ---------- mixing ----------

def mix(video: Path, track: Path, out: Path, start: float = 0.0) -> Path:
    """Replace the video's (silent) audio with `track` from `start` seconds, fading out at the end.
    The picture is copied, not re-encoded, so this takes a second or two."""
    dur = float(run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0",
                     str(video)]).strip())
    tmp = out.with_suffix(".tmp.mp4")
    run(["ffmpeg", "-y", "-v", "error", "-i", str(video), "-ss", f"{max(start, 0):.2f}", "-i", str(track),
         "-map", "0:v", "-map", "1:a", "-c:v", "copy",
         "-af", f"afade=t=in:d=0.15,afade=t=out:st={max(dur - 0.8, 0):.2f}:d=0.8",
         "-c:a", "aac", "-b:a", "192k", "-t", f"{dur:.3f}", "-movflags", "+faststart", str(tmp)])
    tmp.replace(out)
    return out
