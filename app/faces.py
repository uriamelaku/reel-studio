"""Which face regions to blur in a cut.

Boxes come from the face detector samples (every 0.5 s). A cut is short, so one fixed, padded region
per person covers them for the whole cut. Modes:
- "background": blur everyone except the main (largest) face. Default: other people stay anonymous.
- "all": blur every face. Privacy mode, for wider shots where the client should not be identifiable."""
from __future__ import annotations

from typing import Literal, Optional

from .models import FaceBox, Sample


def _iou(a: FaceBox, b: FaceBox) -> float:
    x1, y1 = max(a.x, b.x), max(a.y, b.y)
    x2, y2 = min(a.x + a.w, b.x + b.w), min(a.y + a.h, b.y + b.h)
    inter = max(0.0, x2 - x1) * max(0.0, y2 - y1)
    union = a.w * a.h + b.w * b.h - inter
    return inter / union if union else 0.0


def _union(a: FaceBox, b: FaceBox) -> FaceBox:
    x, y = min(a.x, b.x), min(a.y, b.y)
    return FaceBox(x=x, y=y, w=max(a.x + a.w, b.x + b.w) - x, h=max(a.y + a.h, b.y + b.h) - y)


def _pad(b: FaceBox, k: float = 0.3) -> FaceBox:
    x, y = max(0.0, b.x - b.w * k), max(0.0, b.y - b.h * k)
    return FaceBox(x=x, y=y, w=min(1.0 - x, b.w * (1 + 2 * k)), h=min(1.0 - y, b.h * (1 + 2 * k)))


def tracks(samples: list[Sample], start: float, end: float) -> list[FaceBox]:
    """Group detections in [start, end] into one box per person (greedy, by overlap)."""
    groups: list[FaceBox] = []
    for s in samples:
        if not (start - 0.25 <= s.t <= end + 0.25):
            continue
        for f in s.faces:
            for i, g in enumerate(groups):
                if _iou(f, g) > 0.1:
                    groups[i] = _union(g, f)
                    break
            else:
                groups.append(f)
    return groups


def blur_regions(samples: list[Sample], start: float, end: float,
                 mode: Literal["background", "all"], main_x: Optional[float] = None) -> list[FaceBox]:
    """main_x: where the subject (bride/client) is; her face is never treated as background."""
    people = tracks(samples, start, end)
    if not people:
        return []
    if mode == "background":
        if main_x is not None:
            main = min(people, key=lambda b: abs(b.x + b.w / 2 - main_x))
        else:
            main = max(people, key=lambda b: b.w * b.h)
        people = [p for p in people if p is not main and p.w * p.h < 0.45 * main.w * main.h]
    return [_pad(p) for p in people]
