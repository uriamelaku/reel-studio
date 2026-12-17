"""Edit planner: deterministic. Labelled segments + a style template -> EDL.

The model only says *what is in the footage*; every timing decision is made here, so results are
reproducible, and a new trend is a new JSON file in styles/, not new code.

The same Planner also powers light editing (swap one cut, make it shorter or longer): it rebuilds the
selection state from an existing EDL and changes only what was asked."""
from __future__ import annotations

import json
import math
import random
from pathlib import Path
from typing import Literal, Optional

from pydantic import BaseModel, Field

from .config import settings
from .faces import blur_regions
from .models import EDL, Cut, Label, Prepared, Segment, SplitSide

CLOSEUPS = {Label.closeup_eyes, Label.closeup_lips, Label.detail}
MAX_CUTS_PER_SEGMENT = 2          # per variant
ZOOM_STEPS = [1.0, 1.45, 1.9]     # framings cycled across back-to-back cuts of the same clip

# When the footage has nothing for a step (e.g. a wedding-day clip with no "before"), try these labels next.
# A step that still finds nothing is skipped with a warning; only a missing reveal stops the plan.
FALLBACK: dict[str, list[Label]] = {
    "process": [Label.detail, Label.reveal, Label.reaction],
    "tease": [Label.reveal, Label.application],
    "details": [Label.detail, Label.reveal],
    "reveal": [Label.reaction],
    "reaction": [Label.reveal],
}
ROLE_HE = {"hook": "פתיחה", "before": "לפני", "process": "תהליך", "tease": "הצצה", "reveal": "תוצאה",
           "details": "פרטים", "reaction": "תגובה", "moments": "רגעים", "finale": "סיום"}


class Step(BaseModel):
    role: str
    labels: list[Label]
    beats: float
    repeat: tuple[int, int] = (1, 1)
    bw: bool = False
    speed: float = 1.0          # source seconds per timeline second (<1 = slow motion)
    optional: bool = False
    anchor: Literal["start", "middle", "hero"] = "middle"
    fx: list[str] = Field(default_factory=list)
    slide: int = 0              # story format only


class Style(BaseModel):
    id: str
    name_he: str
    description_he: str = ""
    format: Literal["reel", "story"] = "reel"
    bpm_range: tuple[float, float]
    default_bpm: float
    max_duration: float = 15
    hook_beats: float = 4
    compare: bool = False       # insert a before | after split-screen right before the reveal
    steps: list[Step]

    def step(self, role: str) -> Optional[Step]:
        return next((s for s in self.steps if s.role == role), None)


def load_styles(directory: Path | None = None) -> dict[str, Style]:
    d = directory or settings.styles_dir
    return {s.id: s for s in (Style.model_validate(json.loads(p.read_text(encoding="utf-8"))) for p in sorted(d.glob("*.json")))}


class PlanError(Exception):
    pass


class Recipe(BaseModel):
    """How a variant differs from the style as written, so the 2-3 videos are real alternatives,
    not the same edit at another tempo."""
    name: str
    tempo: float = 1.0      # x the style's BPM
    length: float = 1.0     # x the style's max duration
    speed: float = 1.0      # x every step's source speed (<1 = softer, more slow motion)
    fx: str = ""            # effect added to every cut
    bw: Optional[bool] = None  # None = as the style says; False = all color


RECIPES = [
    Recipe(name="קלאסי"),
    Recipe(name="קצבי וקצר", tempo=1.22, length=0.7, fx="punch", bw=False),
    Recipe(name="רך ואלגנטי", tempo=0.82, speed=0.8, fx="push_in"),
]


def recipe_for(variant: int) -> Recipe:
    return RECIPES[variant % len(RECIPES)]


# Target lengths in seconds. "mix" gives each variant a different length, matching its recipe.
LENGTHS = {"short": 8.0, "medium": 15.0, "long": 28.0}
MIX = ["medium", "short", "long"]  # classic / punchy & short / soft & long


def target_for(length: Optional[str], variant: int) -> Optional[float]:
    if not length:
        return None
    key = MIX[variant % len(MIX)] if length == "mix" else length
    return LENGTHS.get(key)


def variant_bpm(style: Style, variant: int, bpm: Optional[float] = None) -> float:
    if bpm:
        return bpm
    lo, hi = style.bpm_range
    return max(lo * 0.85, min(hi * 1.2, style.default_bpm * recipe_for(variant).tempo))


class Planner:
    def __init__(self, style: Style, prep: Prepared, *, variant: int = 0, bpm: Optional[float] = None,
                 privacy: bool = False, avoid: Optional[list[Cut]] = None, target: Optional[float] = None):
        """avoid: cuts already used by earlier variants; this one prefers other footage where it can.
        target: wanted length in seconds (None: the style's own length for this recipe)."""
        self.style, self.prep, self.variant, self.privacy = style, prep, variant, privacy
        self.recipe = recipe_for(variant)
        self.max_dur = target if (target and style.format != "story") else style.max_duration * self.recipe.length
        # longer targets need more beat-cuts than the style lists: scale its repeat counts up
        self.repeat_scale = max(1, math.ceil(self.max_dur / style.max_duration))
        self.avoid: dict[str, list[tuple[float, float]]] = {}
        for c in avoid or []:
            self.avoid.setdefault(c.media_id, []).append((c.src_start, c.src_start + c.src_dur))
        self.bpm = variant_bpm(style, variant, bpm)
        self.beat = 60.0 / self.bpm
        self.order = {mid: i for i, mid in enumerate(prep.media)}
        self.heroes = {a.media_id: a.hero_time for a in prep.analyses}
        self.used: dict[str, list[tuple[float, float]]] = {}
        self.warnings: list[str] = []
        self.seg_uses: dict[tuple[str, float], int] = {}  # how many cuts each segment gave this variant

        pool = [s for a in prep.analyses for s in a.segments if s.label != Label.other and s.quality >= 3]
        if privacy:  # faces get blurred where the detector runs; elsewhere identifiable shots are dropped
            def can_blur(mid: str) -> bool:
                sig = prep.signals.get(mid)
                return bool(sig and sig.faces_enabled)
            pool = [s for s in pool if not s.face_visible or s.label in CLOSEUPS or can_blur(s.media_id)]
        if not pool:
            raise PlanError("לא נמצא חומר שמיש" + (" במצב פרטיות" if privacy else ""))
        self.pool = pool

        sharp = sorted(s.sharpness for s in pool)
        rng = random.Random(1000 + variant)
        jitter = {id(s): (rng.uniform(-1.5, 1.5) if variant else 0.0) for s in pool}

        def score(s: Segment) -> float:  # sharpness as a percentile: robust across cameras
            pct = 10 * sum(1 for v in sharp if v <= s.sharpness) / len(sharp)
            return 0.55 * s.wow + 0.3 * s.quality + 0.15 * pct + jitter[id(s)]
        self.score = score

    # ---------- selection ----------

    @staticmethod
    def _overlaps(ranges: dict[str, list[tuple[float, float]]], mid: str, a: float, b: float) -> float:
        return sum(max(0.0, min(b, y) - max(a, x)) for x, y in ranges.get(mid, []))

    def _free(self, mid: str, a: float, b: float) -> bool:
        return all(min(b, y) - max(a, x) < 0.3 * (b - a) for x, y in self.used.get(mid, []))

    def mark(self, cut: Cut) -> None:
        self.used.setdefault(cut.media_id, []).append((cut.src_start, cut.src_start + cut.src_dur))

    def take(self, step: Step, skip: int = 0) -> Optional[Cut]:
        """Best unused footage for a step. skip=n returns the n-th alternative (for 'swap this cut')."""
        out_dur = step.beats * self.beat
        speed = step.speed * self.recipe.speed
        fresh = lambda s: 0.0 if self._overlaps(self.avoid, s.media_id, s.start, s.end) < s.length * 0.8 else 3.0  # noqa: E731
        for s in sorted((s for s in self.pool if s.label in step.labels), key=lambda s: self.score(s) - fresh(s),
                        reverse=True):
            info = self.prep.media[s.media_id]
            if self.seg_uses.get((s.media_id, s.start), 0) >= MAX_CUTS_PER_SEGMENT:
                continue  # same shot again and again reads as "not edited": use other footage or fewer cuts
            if info.kind == "photo":
                a, need = 0.0, info.duration
                if not self._free(s.media_id, a, need):
                    continue
            else:
                need = out_dur * speed
                if s.length < need:
                    if s.length < out_dur * 0.5:  # would need slower than 0.5x
                        continue
                    need = s.length
                free = [w for w in _windows(s, need, step.anchor, self.heroes.get(s.media_id))
                        if self._free(s.media_id, w, w + need)]
                # prefer a window no earlier variant used, so variants show different moments
                a = next((w for w in free if self._overlaps(self.avoid, s.media_id, w, w + need) < 0.3 * need),
                         free[0] if free else None)
                if a is None:
                    continue
            if skip:
                skip -= 1
                continue
            cut = Cut(role=step.role, media_id=s.media_id, kind=info.kind, src_start=round(a, 3),
                      src_dur=round(out_dur if info.kind == "photo" else need, 3), out_dur=round(out_dur, 3),
                      bw=step.bw if self.recipe.bw is None else self.recipe.bw, crop_center=_crop_center(s),
                      fx=list(dict.fromkeys(step.fx + ([self.recipe.fx] if self.recipe.fx else []))), slide=step.slide,
                      blur=self._blur(s, a, a + need))
            self.mark(cut)
            self.seg_uses[(s.media_id, s.start)] = self.seg_uses.get((s.media_id, s.start), 0) + 1
            return cut
        return None

    def _blur(self, s: Segment, a: float, b: float):
        sig = self.prep.signals.get(s.media_id)
        if not sig or not sig.faces_enabled:
            return []
        mode = "all" if self.privacy and s.label not in CLOSEUPS else "background"
        return blur_regions(sig.samples, a, b, mode, main_x=s.subject_x)

    # ---------- whole plan ----------

    def build(self) -> EDL:
        by_step: dict[int, list[Cut]] = {}
        # pick order: the reveal first (it is the point of every video), then other required steps, then
        # optional ones, so neither a teaser nor a fallback-filled process can use up the only good reveal
        def priority(i: int) -> tuple[bool, bool]:
            st = self.style.steps[i]
            return st.optional, st.role not in ("reveal", "finale")
        for i in sorted(range(len(self.style.steps)), key=priority):
            step = self.style.steps[i]
            picked = self._fill(step)
            if not picked and not step.optional:
                fb = FALLBACK.get(step.role)
                if fb:
                    picked = self._fill(step.model_copy(update={"labels": fb}))
                if not picked:
                    if step.role == "reveal":
                        raise PlanError("לא נמצא בחומר רגע של תוצאה סופית, וזה הלב של כל סגנון")
                    self.warnings.append(f"לא נמצא בחומר קטע של '{ROLE_HE.get(step.role, step.role)}', אז הסרטון נבנה בלעדיו")
            by_step[i] = self._story_order(picked)
        cuts = [c for i in range(len(self.style.steps)) for c in by_step[i]]
        if not cuts:
            raise PlanError("לא נמצא חומר שמתאים לסגנון הזה")
        cuts = self._compare(cuts)
        while sum(c.out_dur for c in cuts) > self.max_dur + 1e-6:
            i = self._droppable(cuts)
            if i is None:
                break
            cuts.pop(i)
        # a longer target than the style's natural length: keep adding beat-cuts while footage lasts
        while sum(c.out_dur for c in cuts) < self.max_dur * 0.85:
            grown = self._grow(cuts)
            if grown is None or sum(c.out_dur for c in grown) > self.max_dur + 1e-6:
                break
            cuts = grown
        cuts = self._angles(cuts)
        total = sum(c.out_dur for c in cuts)
        if self.max_dur > self.style.max_duration and total < self.max_dur * 0.75:
            self.warnings.append(f"אין מספיק חומר לסרטון של {self.max_dur:.0f} שניות, אז הארוך יצא {total:.0f} שניות")
        return EDL(style_id=self.style.id, format=self.style.format, variant=self.variant, bpm=round(self.bpm, 1),
                   cuts=cuts, hook_dur=self.style.hook_beats * self.beat, name=self.recipe.name)

    def _compare(self, cuts: list[Cut]) -> list[Cut]:
        """Before | after side by side for two beats, right before the reveal: the classic scroll-stopper."""
        if not self.style.compare or self.privacy:
            return cuts
        before = next((c for c in cuts if c.role == "before"), None)
        ri = next((i for i, c in enumerate(cuts) if c.role == "reveal"), None)
        if before is None or ri is None or before.blur or cuts[ri].blur:
            return cuts  # the split view does not blur faces, so it is skipped when someone must stay hidden
        rev = cuts[ri]
        dur = round(2 * self.beat, 3)
        left_dur = min(before.src_dur, dur) if before.kind == "video" else dur
        right_dur = min(rev.src_dur, dur) if rev.kind == "video" else dur
        split = Cut(role="compare", media_id=before.media_id, kind=before.kind, src_start=before.src_start,
                    src_dur=left_dur, out_dur=dur, bw=True, crop_center=before.crop_center, fx=["punch"],
                    split=SplitSide(media_id=rev.media_id, kind=rev.kind, src_start=rev.src_start,
                                    src_dur=right_dur, crop_center=rev.crop_center))
        return cuts[:ri] + [split] + cuts[ri:]

    @staticmethod
    def _angles(cuts: list[Cut]) -> list[Cut]:
        """Back-to-back cuts from the same clip get different framings (wide, closer, close-up on the face),
        the way an editor fakes a second camera. Without it one long clip reads as one long shot."""
        out, run = [], 0
        for i, c in enumerate(cuts):
            same = i > 0 and cuts[i - 1].media_id == c.media_id and c.split is None
            run = run + 1 if same else 0
            if c.split is None and c.kind == "video":
                zoom = ZOOM_STEPS[run % len(ZOOM_STEPS)]
                cx, cy = c.crop_center
                c = c.model_copy(update={"zoom": zoom, "crop_center": (cx, max(0.2, cy - 0.04 * (zoom - 1) * 2))})
            out.append(c)
        return out

    def _fill(self, step: Step) -> list[Cut]:
        n = step.repeat[1] * (self.repeat_scale if step.repeat[1] > 1 else 1)
        return [c for c in (self.take(step) for _ in range(n)) if c]

    def _story_order(self, cuts: list[Cut]) -> list[Cut]:
        return sorted(cuts, key=lambda c: (self.order[c.media_id], c.src_start)) if len(cuts) > 1 else cuts

    @staticmethod
    def _droppable(cuts: list[Cut]) -> Optional[int]:
        """Middle cut of the most repeated role (never the only cut of a role)."""
        reps = [i for i, c in enumerate(cuts) if sum(1 for d in cuts if d.role == c.role) > 1]
        return reps[len(reps) // 2] if reps else None

    # ---------- light editing on an existing EDL ----------

    @classmethod
    def for_edl(cls, style: Style, prep: Prepared, edl: EDL, privacy: bool = False) -> "Planner":
        p = cls(style, prep, variant=edl.variant, bpm=edl.bpm, privacy=privacy)
        for c in edl.cuts:
            p.mark(c)
        return p

    def swap(self, edl: EDL, index: int) -> EDL:
        old = edl.cuts[index]
        step = self.style.step(old.role)
        if step is None:
            raise PlanError("את הקטע הזה אי אפשר להחליף")
        new = self.take(step) or self.take(_widened(step))
        if new is None:
            raise PlanError("אין עוד חומר שמתאים למקום הזה")
        new.bw, new.fx = old.bw, old.fx  # keep the user's look; only the footage changes
        cuts = list(edl.cuts)
        cuts[index] = new
        return edl.model_copy(update={"cuts": cuts})

    def shorter(self, edl: EDL) -> EDL:
        i = self._droppable(edl.cuts)
        if i is None:
            raise PlanError("זה כבר הכי קצר שהסגנון מאפשר")
        return edl.model_copy(update={"cuts": [c for j, c in enumerate(edl.cuts) if j != i]})

    def _grow(self, cuts: list[Cut]) -> Optional[list[Cut]]:
        """One more beat-cut in the first repeating step that still has footage, or None."""
        for step in self.style.steps:
            if step.repeat[1] > 1:
                new = self.take(step) or self.take(_widened(step))
                if new:
                    same = [i for i, c in enumerate(cuts) if c.role == step.role]
                    at = (same[-1] + 1) if same else len(cuts)
                    return cuts[:at] + [new] + cuts[at:]
        return None

    def longer(self, edl: EDL) -> EDL:
        cuts = self._grow(edl.cuts)
        if cuts is None:
            raise PlanError("אין עוד חומר להוסיף")
        return edl.model_copy(update={"cuts": cuts})


def plan(style: Style, prep: Prepared, *, variant: int = 0, bpm: Optional[float] = None,
         privacy: bool = False) -> EDL:
    return Planner(style, prep, variant=variant, bpm=bpm, privacy=privacy).build()


def _crop_center(s: Segment) -> tuple[float, float]:
    """Center of the vertical crop: the subject's face if found, else where the model put the subject."""
    if s.face_center:
        return s.face_center
    return (s.subject_x if s.subject_x is not None else 0.5, 0.42)


def _widened(step: Step) -> Step:
    """The step with its fallback labels added (for swaps and 'longer' on sparse footage)."""
    extra = [label for label in FALLBACK.get(step.role, []) if label not in step.labels]
    return step.model_copy(update={"labels": step.labels + extra})


def _windows(s: Segment, need: float, anchor: str, hero: Optional[float]):
    """Where in a segment a cut can come from: the anchored window first, then other non-overlapping
    windows nearest to it. Long clips (a 30 s reveal) can feed several different cuts this way."""
    first = _anchor(s, need, anchor, hero)
    yield first
    if s.length >= 2 * need:
        starts = [s.start + k * need for k in range(int((s.length - need) // need) + 1)]
        yield from sorted(starts, key=lambda a: abs(a - first))


def _anchor(s: Segment, need: float, anchor: str, hero: Optional[float]) -> float:
    if anchor == "start":
        a = s.start + min(0.3, (s.length - need) / 2)
    elif anchor == "hero" and hero is not None and s.start <= hero <= s.end:
        a = hero - need / 2
    else:
        a = s.start + (s.length - need) / 2
    return max(s.start, min(a, s.end - need))
