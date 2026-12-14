import os

from .base import VideoAnalyzer, enrich
from .fake import FakeAnalyzer


def get_analyzer(fake: bool = False) -> VideoAnalyzer:
    if fake or os.getenv("ANALYZER") == "fake":
        return FakeAnalyzer()
    from .gemini import GeminiAnalyzer
    return GeminiAnalyzer()


__all__ = ["VideoAnalyzer", "FakeAnalyzer", "get_analyzer", "enrich"]
