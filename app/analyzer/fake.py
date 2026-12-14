"""Offline analyzer for tests and for developing without spending API credit.

It fakes a plausible makeup timeline: the first ~15% of a clip is 'before', the last ~25% is 'reveal'
(with a 'reaction' tail on longer clips), and the middle alternates application / close-ups.
Scores come from the measured sharpness so the planner still has something real to rank on."""
from __future__ import annotations

from pathlib import Path

from ..models import GeminiClipResult, GeminiPhotoResult, GeminiSegment, HookResult, Label, MediaInfo
from .base import VideoAnalyzer

_MIDDLE = [Label.application, Label.closeup_eyes, Label.application, Label.closeup_lips, Label.detail]


class FakeAnalyzer(VideoAnalyzer):
    name = "fake"

    def analyze_video(self, info: MediaInfo, proxy: Path) -> GeminiClipResult:
        d = info.duration
        segs = [GeminiSegment(start_sec=0, end_sec=d * 0.15, label=Label.before, quality=7, wow=4,
                              face_fully_visible=True, subject_x=0.5, note="bare face")]
        mid_a, mid_b = d * 0.15, d * 0.75
        n = max(1, int((mid_b - mid_a) // 1.5))
        step = (mid_b - mid_a) / n
        for i in range(n):
            segs.append(GeminiSegment(start_sec=mid_a + i * step, end_sec=mid_a + (i + 1) * step,
                                      label=_MIDDLE[i % len(_MIDDLE)], quality=6 + i % 3, wow=4 + i % 4,
                                      face_fully_visible=_MIDDLE[i % len(_MIDDLE)] == Label.application, subject_x=0.5,
                                      note="working"))
        tail = Label.reaction if d > 8 else Label.reveal
        segs.append(GeminiSegment(start_sec=d * 0.75, end_sec=d * 0.92, label=Label.reveal, quality=9, wow=9,
                                  face_fully_visible=True, subject_x=0.5, note="final look"))
        segs.append(GeminiSegment(start_sec=d * 0.92, end_sec=d, label=tail, quality=7, wow=7,
                                  face_fully_visible=True, subject_x=0.5, note="smile"))
        return GeminiClipResult(segments=segs, hero_time_sec=d * 0.82, summary="evening makeup, before to after")

    def analyze_photo(self, info: MediaInfo, proxy: Path) -> GeminiPhotoResult:
        label = Label.before if "before" in Path(info.path).stem.lower() else Label.reveal
        return GeminiPhotoResult(label=label, quality=8, wow=8 if label == Label.reveal else 4,
                                 face_fully_visible=True, note="photo")

    def suggest_hooks(self, summaries: list[str], style_name: str) -> HookResult:
        return HookResult(hooks=["חכו לסוף, היא לא האמינה", "מאיפור ערב לאיפור כלה", "ככה נראית ביטחון עצמי"],
                          caption="עוד ערב, עוד לוק שאני גאה בו. לתיאום: בהודעה פרטית",
                          hashtags=["איפור", "איפורכלות", "מאפרת", "makeup", "bridalmakeup", "glam",
                                    "beforeandafter", "makeupartist"])
