import pytest

from app.models import Cut, FaceBox
from app.render import render_cut
from app.signals import probe


@pytest.mark.parametrize("box", [FaceBox(x=0.1, y=0.05, w=0.8, h=0.9),   # huge face (close-up)
                                 FaceBox(x=0.5, y=0.5, w=0.02, h=0.02),  # tiny background face
                                 FaceBox(x=0.0, y=0.0, w=1.0, h=1.0)])   # whole frame
def test_face_blur_any_size(footage, tmp_path, box):
    info = probe(footage / "IMG_0002.mov", "m00")
    cut = Cut(role="reveal", media_id="m00", kind="video", src_start=1, src_dur=1, out_dur=1,
              blur=[box], fx=["flash", "punch"])
    assert render_cut(cut, info, tmp_path / "c.mp4").stat().st_size > 1000
