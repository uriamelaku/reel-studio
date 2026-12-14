"""Per-cut visual effects.

Each effect is a small function (cut, W, H) -> FFmpeg filter fragment. It runs after the cut is already
W x H at timeline speed, so `t` is seconds from the start of the cut. To add an effect: write a function,
register it with @effect("name"), and list the name under "fx" in a style JSON."""
from __future__ import annotations

import logging
from typing import Callable

from .models import Cut

log = logging.getLogger(__name__)
EffectFn = Callable[[Cut, int, int], str]
EFFECTS: dict[str, EffectFn] = {}


def effect(name: str) -> Callable[[EffectFn], EffectFn]:
    def register(fn: EffectFn) -> EffectFn:
        EFFECTS[name] = fn
        return fn
    return register


def _zoom(W: int, H: int, factor: str) -> str:
    """Scale by a per-frame factor (>= 1) and crop back to W x H around the center."""
    return f"scale=w='trunc({W}*({factor})/2)*2':h=-2:eval=frame,crop={W}:{H}"


@effect("flash")
def flash(cut: Cut, W: int, H: int) -> str:
    """White flash on the first frames: marks the drop."""
    return "fade=t=in:st=0:d=0.15:color=white"


@effect("punch")
def punch(cut: Cut, W: int, H: int) -> str:
    """Quick zoom-in that settles back: the 'hit' on a beat."""
    return _zoom(W, H, "1+0.16*max(0\\,1-t/0.35)")


@effect("push_in")
def push_in(cut: Cut, W: int, H: int) -> str:
    """Slow continuous zoom over the whole cut: makes a held shot feel alive."""
    return _zoom(W, H, f"1+0.07*min(t/{max(cut.out_dur, 0.1):.3f}\\,1)")


@effect("fade_out")
def fade_out(cut: Cut, W: int, H: int) -> str:
    return f"fade=t=out:st={max(cut.out_dur - 0.35, 0):.3f}:d=0.35"


def filters_for(cut: Cut, W: int, H: int) -> list[str]:
    out = []
    for name in cut.fx:
        fn = EFFECTS.get(name)
        if fn is None:
            log.warning("unknown effect '%s' ignored", name)
            continue
        out.append(fn(cut, W, H))
    return out
