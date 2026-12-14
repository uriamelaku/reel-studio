import json
import subprocess
import wave

import numpy as np
import pytest

from app import music
from app.config import settings


def click_track(path, bpm, seconds=12, sr=22050):
    x = np.zeros(int(sr * seconds))
    n = int(0.05 * sr)
    env = np.exp(-np.arange(n) / (0.01 * sr)) * np.sin(2 * np.pi * 60 * np.arange(n) / sr)
    for k in range(int(seconds * bpm / 60)):
        i = int(k * 60 / bpm * sr)
        x[i:i + n] += env[: len(x[i:i + n])]
    with wave.open(str(path), "wb") as w:
        w.setnchannels(1), w.setsampwidth(2), w.setframerate(sr)
        w.writeframes((np.clip(x, -1, 1) * 30000).astype(np.int16).tobytes())
    return path


@pytest.mark.parametrize("bpm", [96, 120, 138])
def test_bpm_estimate(tmp_path, bpm):
    assert abs(music.estimate_bpm(str(click_track(tmp_path / "c.wav", bpm))) - bpm) < 2


def test_library_and_mix(tmp_path, footage, monkeypatch):
    monkeypatch.setattr(music, "LIBRARY_DIR", tmp_path / "lib")
    object.__setattr__(settings, "cache_dir_env", str(tmp_path / "cache"))
    (tmp_path / "lib").mkdir()
    click_track(tmp_path / "lib" / "Soft_Piano.wav", 100)
    (tmp_path / "lib" / "notes.txt").write_text("not audio")
    lib = music.library()
    assert [t.id for t in lib] == ["Soft_Piano.wav"] and abs(lib[0].bpm - 100) < 2
    assert music.library_file("../../etc/passwd") is None

    video = footage / "IMG_0001.mp4"
    out = music.mix(video, music.library_file("Soft_Piano.wav"), tmp_path / "v_music.mp4", start=1)
    info = json.loads(subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type",
                                      "-show_entries", "format=duration", "-of", "json", str(out)],
                                     capture_output=True, text=True).stdout)
    assert {s["codec_type"] for s in info["streams"]} == {"video", "audio"}
