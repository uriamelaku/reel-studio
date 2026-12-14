import subprocess
from pathlib import Path

import pytest


def _ff(*args):
    subprocess.run(["ffmpeg", "-y", "-v", "error", *args], check=True)


@pytest.fixture(scope="session")
def footage(tmp_path_factory) -> Path:
    """Synthetic 'shoot': a vertical clip with audio, a landscape clip, and an 'after' photo."""
    d = tmp_path_factory.mktemp("footage")
    _ff("-f", "lavfi", "-i", "testsrc2=size=720x1280:rate=30:duration=12", "-f", "lavfi", "-i", "sine=d=12",
        "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", "-shortest", str(d / "IMG_0001.mp4"))
    _ff("-f", "lavfi", "-i", "smptebars=size=1280x720:rate=30:duration=9", "-c:v", "libx264",
        "-preset", "ultrafast", str(d / "IMG_0002.mov"))
    _ff("-f", "lavfi", "-i", "mandelbrot=size=900x1200", "-frames:v", "1", str(d / "IMG_0003_after.jpg"))
    return d
