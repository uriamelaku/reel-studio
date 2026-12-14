"""Content-addressed analysis cache: the same file is never analysed (or paid for) twice,
across styles, edits and even new projects that reuse a clip."""
from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Optional

from .models import ClipAnalysis, Signals

# bump when prompts or the analysis schema change, so old results are not reused
CACHE_VERSION = "v2"  # v2: subject_x


def file_key(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while chunk := f.read(1 << 20):
            h.update(chunk)
    return h.hexdigest()[:32]


class AnalysisCache:
    def __init__(self, root: Path, analyzer_name: str):
        tag = hashlib.sha1(f"{CACHE_VERSION}:{analyzer_name}".encode()).hexdigest()[:8]
        self.dir = root / "analysis" / tag
        self.dir.mkdir(parents=True, exist_ok=True)

    def get(self, key: str, media_id: str) -> Optional[tuple[ClipAnalysis, Signals]]:
        f = self.dir / f"{key}.json"
        if not f.exists():
            return None
        data = json.loads(f.read_text(encoding="utf-8"))
        a, s = ClipAnalysis.model_validate(data["analysis"]), Signals.model_validate(data["signals"])
        a.media_id = s.media_id = media_id
        for seg in a.segments:
            seg.media_id = media_id
        f.touch()  # keep recently used entries alive through cleanup
        return a, s

    def put(self, key: str, analysis: ClipAnalysis, signals: Signals) -> None:
        tmp = self.dir / f"{key}.tmp"
        tmp.write_text(json.dumps({"analysis": analysis.model_dump(mode="json"),
                                   "signals": signals.model_dump(mode="json")}), encoding="utf-8")
        tmp.replace(self.dir / f"{key}.json")
