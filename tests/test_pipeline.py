import json
import subprocess

from app.analyzer import FakeAnalyzer
from app.config import settings
from app.models import EditOps
from app.pipeline import edit, generate, prepare


def probe(f):
    out = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "stream=codec_type,width,height",
                          "-show_entries", "format=duration", "-of", "json", str(f)], capture_output=True, text=True)
    return json.loads(out.stdout)


class CountingFake(FakeAnalyzer):
    calls = 0

    def analyze_video(self, info, proxy):
        CountingFake.calls += 1
        return super().analyze_video(info, proxy)


def test_end_to_end_cache_and_edit(footage, tmp_path):
    object.__setattr__(settings, "cache_dir_env", str(tmp_path / "cache"))
    files = sorted(footage.iterdir())
    prep = prepare(files, tmp_path / "p1", CountingFake())
    assert CountingFake.calls == 2
    prepare(files, tmp_path / "p2", CountingFake())  # same files, new project: served from cache
    assert CountingFake.calls == 2

    res = generate(prep, "before_after_beat", tmp_path / "p1", variants=2)
    assert len(res.variants) == 2 and len(res.hooks) == 3 and res.hashtags
    out = tmp_path / "p1" / "out"
    for v in res.variants:
        info = probe(out / v.files[0])
        video = next(s for s in info["streams"] if s["codec_type"] == "video")
        assert (video["width"], video["height"]) == (1080, 1920)
        assert abs(float(info["format"]["duration"]) - v.duration) < 0.25
        assert (out / v.cover).exists() and len(v.thumbs) == len(v.edl.cuts)

    res = edit(prep, res, 1, EditOps(hook_text="טקסט שלי", bw=False, length="shorter"), tmp_path / "p1")
    v1 = res.variants[0]
    assert v1.version == 2 and v1.edl.hook_text == "טקסט שלי" and not any(c.bw for c in v1.edl.cuts)

    stories = generate(prep, "stories", tmp_path / "p1")
    assert len(stories.variants) == 1 and len(stories.variants[0].files) == 3
