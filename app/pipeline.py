"""Orchestration in three verbs:

  prepare()  footage -> Prepared        probe, cheap signals, Gemini labels, hooks. Cached per file, done once.
  generate() Prepared + style -> result plan 2-3 variants and render them. Free: no API calls.
  edit()     result + one change         re-plan and re-render a single variant. Free.
"""
from __future__ import annotations

import logging
import shutil
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Callable, Optional

from . import trends
from .analyzer import VideoAnalyzer
from .cache import CACHE_VERSION, AnalysisCache, file_key
from .config import settings
from .models import EDL, EditOps, Prepared, ProjectResult, Variant
from .planner import PlanError, Planner, load_styles, target_for
from .render import render
from .signals import compute_signals, make_proxy, probe

log = logging.getLogger(__name__)
Progress = Callable[[str, float], None]
_quiet: Progress = lambda s, p: None

# Rough Gemini Flash price per 1M tokens (input, output) for the cost log. Update if pricing changes.
PRICE_IN, PRICE_OUT = 1.50, 7.50


# ---------- 1. prepare ----------

def prepare(inputs: list[Path], work: Path, analyzer: VideoAnalyzer, *, hook: bool = True,
            progress: Progress = _quiet) -> Prepared:
    saved = work / "prepared.json"
    if saved.exists():
        prep = Prepared.model_validate_json(saved.read_text(encoding="utf-8"))
        if prep.version == CACHE_VERSION:
            return prep
    work.mkdir(parents=True, exist_ok=True)
    cache = AnalysisCache(settings.cache_dir, analyzer.name)
    inputs = sorted(inputs, key=lambda p: p.name)  # phone names (IMG_1234) are chronological

    progress("preparing", 0.05)
    media = {f"m{i:02d}": probe(p, f"m{i:02d}") for i, p in enumerate(inputs)}
    keys = {mid: file_key(Path(info.path)) for mid, info in media.items()}

    def one(mid: str):
        hit = cache.get(keys[mid], mid)
        if hit:
            return mid, hit[1], hit[0]
        info = media[mid]
        proxy = make_proxy(info, work / "proxy")
        sig = compute_signals(info, proxy)
        analysis = analyzer.analyze(info, proxy, sig)
        cache.put(keys[mid], analysis, sig)
        return mid, sig, analysis

    progress("analyzing", 0.2)
    with ThreadPoolExecutor(max_workers=3) as ex:
        done = list(ex.map(one, media))
    prep = Prepared(media=media, signals={m: s for m, s, _ in done}, analyses=[a for _, _, a in done],
                    version=CACHE_VERSION)

    if hook:
        try:
            prep.hooks = analyzer.suggest_hooks([a.summary for a in prep.analyses], "סרטון איפור קצר")
        except Exception as e:
            log.warning("hook suggestions failed: %s", e)

    tin, tout = getattr(analyzer, "tokens_in", 0), getattr(analyzer, "tokens_out", 0)
    if tin:
        log.info("gemini tokens in=%d out=%d  ~$%.3f", tin, tout, tin / 1e6 * PRICE_IN + tout / 1e6 * PRICE_OUT)
    saved.write_text(prep.model_dump_json(), encoding="utf-8")
    shutil.rmtree(work / "proxy", ignore_errors=True)
    return prep


# ---------- 2. generate ----------

def generate(prep: Prepared, style_id: str, work: Path, *, variants: int = 3, privacy: bool = False,
             bpm: Optional[float] = None, hook: bool = True, music: Optional[Path] = None,
             length: Optional[str] = "mix", progress: Progress = _quiet) -> ProjectResult:
    """length: "mix" (each variant a different length), "short", "medium", "long", or None (style default)."""
    style = _style(style_id)
    if style.format == "story":
        variants = 1
    hooks = prep.hooks
    result = ProjectResult(style_id=style.id, privacy=privacy, variants=[],
                           hooks=hooks.hooks if hooks else [], caption=hooks.caption if hooks else "",
                           hashtags=hooks.hashtags if hooks else [])

    progress("planning", 0.55)
    edls: list[EDL] = []
    seen = set()
    for v in range(variants * 2):  # a few extra seeds in case some produce the same edit
        if len(edls) == variants:
            break
        try:
            planner = Planner(style, prep, variant=v, bpm=bpm, privacy=privacy,
                              avoid=[c for e in edls for c in e.cuts], target=target_for(length, v))
            edl = planner.build()
            result.warnings += [w for w in planner.warnings if w not in result.warnings]
        except PlanError as e:
            if not edls:
                raise
            result.warnings.append(str(e))
            break
        key = (edl.bpm, tuple((c.media_id, round(c.src_start, 1), c.role) for c in edl.cuts))
        if key in seen:
            continue
        seen.add(key)
        if hook and result.hooks:
            edl.hook_text = result.hooks[len(edls) % len(result.hooks)]
        edls.append(edl)

    out = work / "out"
    shutil.rmtree(out, ignore_errors=True)  # a new style replaces the previous videos
    for i, edl in enumerate(edls):
        progress(f"rendering {i + 1}/{len(edls)}", 0.6 + 0.38 * i / len(edls))
        result.variants.append(_render_variant(i + 1, edl, prep, style.id, work, music))
    _save(work, result)
    progress("done", 1.0)
    return result


# ---------- 3. edit ----------

def edit(prep: Prepared, result: ProjectResult, index: int, ops: EditOps, work: Path) -> ProjectResult:
    v = next((x for x in result.variants if x.index == index), None)
    if v is None:
        raise PlanError("הגרסה לא נמצאה")
    style = _style(result.style_id)
    edl = v.edl
    planner = Planner.for_edl(style, prep, edl, privacy=result.privacy)

    if ops.swap is not None:
        if not 0 <= ops.swap < len(edl.cuts):
            raise PlanError("הקטע לא נמצא")
        edl = planner.swap(edl, ops.swap)
    if ops.length == "shorter":
        edl = planner.shorter(edl)
    elif ops.length == "longer":
        edl = planner.longer(edl)
    if ops.bw is not None:
        style_bw = {s.role: s.bw for s in style.steps}
        edl = edl.model_copy(update={"cuts": [c.model_copy(update={"bw": ops.bw and style_bw.get(c.role, False)})
                                              for c in edl.cuts]})
    if ops.hook_text is not None:
        edl = edl.model_copy(update={"hook_text": ops.hook_text.strip() or None})

    new = _render_variant(index, edl, prep, style.id, work, music=None)
    new.version = v.version + 1
    result.variants = [new if x.index == index else x for x in result.variants]
    _save(work, result)
    return result


# ---------- helpers ----------

def _style(style_id: str):
    styles = load_styles()
    if style_id not in styles:
        raise ValueError(f"unknown style '{style_id}'. options: {', '.join(styles)}")
    return styles[style_id]


def _render_variant(index: int, edl: EDL, prep: Prepared, style_id: str, work: Path,
                    music: Optional[Path]) -> Variant:
    r = render(edl, prep.media, work / "out", f"v{index}", work / f"tmp_{index}", music=music)
    return Variant(index=index, files=r.files, cover=r.cover, thumbs=r.thumbs, duration=round(edl.duration, 2),
                   edl=edl, songs=trends.suggest(_style(style_id), edl.bpm))


def _save(work: Path, result: ProjectResult) -> None:
    (work / "result.json").write_text(result.model_dump_json(indent=2), encoding="utf-8")


def load_result(work: Path) -> Optional[ProjectResult]:
    f = work / "result.json"
    return ProjectResult.model_validate_json(f.read_text(encoding="utf-8")) if f.exists() else None


def run_project(inputs: list[Path], style_id: str, work: Path, analyzer: VideoAnalyzer, *, variants: int = 3,
                privacy: bool = False, bpm: Optional[float] = None, hook: bool = True,
                music: Optional[Path] = None, progress: Progress = _quiet) -> ProjectResult:
    """prepare + generate in one call (CLI and tests)."""
    prep = prepare(inputs, work, analyzer, hook=hook, progress=progress)
    return generate(prep, style_id, work, variants=variants, privacy=privacy, bpm=bpm, hook=hook,
                    music=music, progress=progress)

