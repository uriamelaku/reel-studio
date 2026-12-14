"""Provider-agnostic interface. Swap Gemini for anything else by implementing VideoAnalyzer."""
from __future__ import annotations

from abc import ABC, abstractmethod
from pathlib import Path

from ..models import ClipAnalysis, GeminiClipResult, GeminiPhotoResult, HookResult, MediaInfo, Segment, Signals


class VideoAnalyzer(ABC):
    name: str = "base"  # part of the cache key: different analyzers never share cached results

    @abstractmethod
    def analyze_video(self, info: MediaInfo, proxy: Path) -> GeminiClipResult: ...

    @abstractmethod
    def analyze_photo(self, info: MediaInfo, proxy: Path) -> GeminiPhotoResult: ...

    @abstractmethod
    def suggest_hooks(self, summaries: list[str], style_name: str) -> HookResult: ...

    # ---- shared: turn raw provider output into validated, signal-enriched segments ----

    def analyze(self, info: MediaInfo, proxy: Path, sig: Signals) -> ClipAnalysis:
        if info.kind == "photo":
            r = self.analyze_photo(info, proxy)
            seg = Segment(media_id=info.id, start=0.0, end=info.duration, label=r.label,
                          quality=r.quality, wow=r.wow, face_visible=r.face_fully_visible, note=r.note)
            return enrich(ClipAnalysis(media_id=info.id, segments=[seg], hero_time=0.0, summary=r.note), sig)

        r = self.analyze_video(info, proxy)
        segs = []
        for s in r.segments:
            a, b = max(0.0, s.start_sec), min(info.duration, s.end_sec)
            if b - a < 0.3:
                continue
            segs.append(Segment(media_id=info.id, start=a, end=b, label=s.label,
                                quality=_clamp(s.quality), wow=_clamp(s.wow),
                                face_visible=s.face_fully_visible, note=s.note,
                                subject_x=min(1.0, max(0.0, s.subject_x))))
        segs.sort(key=lambda s: s.start)
        hero = r.hero_time_sec if 0 <= r.hero_time_sec <= info.duration else None
        return enrich(ClipAnalysis(media_id=info.id, segments=segs, hero_time=hero, summary=r.summary), sig)


def _clamp(v: int) -> int:
    return max(1, min(10, int(v)))


def enrich(a: ClipAnalysis, sig: Signals) -> ClipAnalysis:
    """Attach measured sharpness + face position to each segment, and let measurements veto the model:
    if the model says 'no face' but the detector clearly sees a big face, trust the detector (privacy first)."""
    for seg in a.segments:
        inside = [s for s in sig.samples if seg.start <= s.t <= seg.end] or sig.samples[:1]
        if not inside:
            continue
        seg.sharpness = sum(s.sharpness for s in inside) / len(inside)
        faces = [f for s in inside for f in s.faces]
        if faces:
            # the subject's face: nearest to where the model says the made-up person is, else the biggest
            if seg.subject_x is not None:
                big = min(faces, key=lambda f: abs(f.x + f.w / 2 - seg.subject_x) - f.w * 0.5)
            else:
                big = max(faces, key=lambda f: f.w * f.h)
            seg.face_center = (big.x + big.w / 2, big.y + big.h / 2)
            if sig.faces_enabled and big.w * big.h > 0.04 and seg.label not in ("closeup_eyes", "closeup_lips"):
                seg.face_visible = True
    return a
