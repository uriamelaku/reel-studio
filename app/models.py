"""Shared data types for the pipeline.

Flow: MediaInfo (probe) -> Signals (cheap CV) -> ClipAnalysis (Gemini) -> EDL (planner) -> mp4 (render)
"""
from __future__ import annotations

from enum import Enum
from typing import Optional

from pydantic import BaseModel, Field


class Label(str, Enum):
    before = "before"              # bare face / starting point
    application = "application"    # makeup being applied (general)
    closeup_eyes = "closeup_eyes"  # tight shot of eyes / lashes / liner
    closeup_lips = "closeup_lips"  # tight shot of lips
    detail = "detail"              # products, brushes, skin texture, hands
    reveal = "reveal"              # finished look, the "after"
    reaction = "reaction"          # client reacting to the result
    other = "other"                # unusable / unrelated


# ---------- probe + cheap signals ----------

class MediaInfo(BaseModel):
    id: str
    path: str
    kind: str  # "video" | "photo"
    duration: float
    width: int
    height: int
    fps: float = 30.0
    has_audio: bool = False


class FaceBox(BaseModel):
    # normalized 0..1 in the (rotation-corrected) frame
    x: float
    y: float
    w: float
    h: float


class Sample(BaseModel):
    t: float
    sharpness: float      # variance of Laplacian on the proxy frame
    brightness: float     # 0..255 mean luma
    faces: list[FaceBox] = Field(default_factory=list)


class Signals(BaseModel):
    media_id: str
    shots: list[tuple[float, float]]
    samples: list[Sample]
    faces_enabled: bool = False


# ---------- semantic analysis (what Gemini returns) ----------

class GeminiSegment(BaseModel):
    """Schema sent to Gemini. Keep it flat and simple: structured output works best that way."""
    start_sec: float
    end_sec: float
    label: Label
    quality: int = Field(description="1-10: focus, light, framing, stability")
    wow: int = Field(description="1-10: how visually striking / scroll-stopping this moment is")
    face_fully_visible: bool = Field(description="true if the client's whole face is identifiable")
    subject_x: float = Field(description="0-1: horizontal center of the person whose makeup this is "
                                         "(0 = left edge, 1 = right edge); 0.5 if unclear")
    note: str = Field(description="max 10 words, English")


class GeminiClipResult(BaseModel):
    segments: list[GeminiSegment]
    hero_time_sec: float = Field(description="single best timestamp to show the finished look")
    summary: str = Field(description="one sentence, English")


class GeminiPhotoResult(BaseModel):
    label: Label
    quality: int
    wow: int
    face_fully_visible: bool
    note: str


class HookResult(BaseModel):
    hooks: list[str] = Field(description="3 short Hebrew opening lines, max 8 words each")
    caption: str = Field(description="Hebrew post caption, 1-2 sentences")
    hashtags: list[str] = Field(description="8-12 hashtags, Hebrew and English mix, without #")


class Segment(BaseModel):
    media_id: str
    start: float
    end: float
    label: Label
    quality: int
    wow: int
    face_visible: bool
    note: str = ""
    # filled from Signals
    sharpness: float = 0.0
    face_center: Optional[tuple[float, float]] = None
    subject_x: Optional[float] = None  # where the made-up person is, per the model (for vertical crops)

    @property
    def length(self) -> float:
        return self.end - self.start


class ClipAnalysis(BaseModel):
    media_id: str
    segments: list[Segment]
    hero_time: Optional[float] = None
    summary: str = ""


# ---------- edit plan ----------

class SplitSide(BaseModel):
    """The right half of a before/after split-screen cut (the left half is the cut's own source)."""
    media_id: str
    kind: str
    src_start: float
    src_dur: float
    crop_center: tuple[float, float] = (0.5, 0.5)


class Cut(BaseModel):
    role: str
    media_id: str
    kind: str              # video | photo
    src_start: float
    src_dur: float         # seconds taken from source
    out_dur: float         # seconds on the timeline
    bw: bool = False
    crop_center: tuple[float, float] = (0.5, 0.5)
    fx: list[str] = Field(default_factory=list)       # names from app/effects.py
    blur: list[FaceBox] = Field(default_factory=list)  # face regions to blur (normalized, source frame)
    slide: int = 0                                     # story format: which slide this cut belongs to
    zoom: float = 1.0                                  # >1 = punch-in on the face ("second camera" angle)
    split: Optional[SplitSide] = None                  # before | after side by side

    @property
    def speed(self) -> float:
        return self.src_dur / self.out_dur if self.out_dur else 1.0


class EDL(BaseModel):
    style_id: str
    format: str = "reel"   # reel: one video | story: one video per slide
    variant: int
    bpm: float
    cuts: list[Cut]
    hook_text: Optional[str] = None
    hook_dur: float = 2.0
    name: str = ""         # the variant's character, shown in the app ("קצבי וקצר")

    @property
    def duration(self) -> float:
        return sum(c.out_dur for c in self.cuts)

    def slides(self) -> list[list[Cut]]:
        if self.format != "story":
            return [self.cuts]
        ids = sorted({c.slide for c in self.cuts})
        return [[c for c in self.cuts if c.slide == i] for i in ids]


class SongSuggestion(BaseModel):
    title: str
    artist: str
    bpm: float
    genre: str
    why: str = ""


class Variant(BaseModel):
    index: int
    files: list[str]                 # file names inside the project's out/ folder
    cover: Optional[str] = None
    thumbs: list[str] = Field(default_factory=list)  # one small frame per cut, for the editor
    duration: float
    edl: EDL
    songs: list[SongSuggestion] = Field(default_factory=list)
    version: int = 1                 # bumps on every edit (cache-busting for the UI)


class ProjectResult(BaseModel):
    style_id: str = ""
    privacy: bool = False
    variants: list[Variant]
    hooks: list[str] = Field(default_factory=list)
    caption: str = ""
    hashtags: list[str] = Field(default_factory=list)
    warnings: list[str] = Field(default_factory=list)


class EditOps(BaseModel):
    """One light edit on a finished variant. Only the fields that are set are applied."""
    hook_text: Optional[str] = None      # new on-screen text ("" removes it)
    bw: Optional[bool] = None            # False: everything in color; True: the style's black-and-white moments
    swap: Optional[int] = None           # index of a cut to replace with the next-best footage
    length: Optional[str] = None         # "shorter" | "longer"


class Prepared(BaseModel):
    """Everything known about a project's footage. Computed once, reused by every style and edit."""
    media: dict[str, MediaInfo]
    signals: dict[str, Signals]
    analyses: list[ClipAnalysis]
    hooks: Optional[HookResult] = None
    version: str = ""  # cache version it was made with; older ones are recomputed
