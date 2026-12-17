"""Hebrew on-screen text. FFmpeg's drawtext has unreliable RTL/bidi support, so we shape text with
Pillow + libraqm (proper Hebrew, mixed Hebrew/English/numbers) into a transparent PNG and overlay it."""
from __future__ import annotations

from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont, features

from .config import settings

RTL_OK = features.check("raqm")

try:  # fallback when libraqm/FriBiDi is missing (common on Windows): reorder Hebrew ourselves
    from bidi import get_display
except ImportError:  # older python-bidi
    from bidi.algorithm import get_display


def _font(size: int) -> ImageFont.FreeTypeFont:
    engine = ImageFont.Layout.RAQM if RTL_OK else ImageFont.Layout.BASIC
    f = ImageFont.truetype(str(settings.font_path), size, layout_engine=engine)
    try:
        f.set_variation_by_name("ExtraBold")
    except Exception:
        try:
            f.set_variation_by_name(b"ExtraBold")
        except Exception:
            pass
    return f


def _wrap(draw: ImageDraw.ImageDraw, text: str, font, max_w: int, kw: dict) -> list[str]:
    lines, cur = [], ""
    for word in text.split():
        trial = f"{cur} {word}".strip()
        if draw.textlength(trial, font=font, **kw) <= max_w or not cur:
            cur = trial
        else:
            lines.append(cur)
            cur = word
    if cur:
        lines.append(cur)
    return lines


def render_text_png(text: str, out: Path, w: int | None = None, h: int | None = None,
                    size: int = 76, y_frac: float = 0.14) -> Path:
    w, h = w or settings.out_w, h or settings.out_h
    font = _font(size)
    kw = {"direction": "rtl", "language": "he"} if RTL_OK else {}
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    probe = ImageDraw.Draw(img)
    lines = _wrap(probe, text, font, int(w * 0.82), kw)
    line_h = int(size * 1.25)
    y0 = int(h * y_frac)

    # soft shadow layer for legibility on any footage, then crisp white text on top
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd, td = ImageDraw.Draw(shadow), ImageDraw.Draw(img)
    for i, line in enumerate(lines):
        shown = line if RTL_OK else get_display(line)  # wrap on logical text, reorder per line
        lw = td.textlength(shown, font=font, **kw)
        x, y = (w - lw) / 2, y0 + i * line_h
        sd.text((x + 3, y + 4), shown, font=font, fill=(0, 0, 0, 200), **kw)
        td.text((x, y), shown, font=font, fill=(255, 255, 255, 255), **kw)
    shadow = shadow.filter(ImageFilter.GaussianBlur(7))
    Image.alpha_composite(shadow, img).save(out)
    return out


def render_split_labels(out: Path, w: int | None = None, h: int | None = None, size: int = 58) -> Path:
    """'לפני' over the left half and 'אחרי' over the right half, near the bottom, for split-screen cuts."""
    w, h = w or settings.out_w, h or settings.out_h
    font = _font(size)
    kw = {"direction": "rtl", "language": "he"} if RTL_OK else {}
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    td, sd = ImageDraw.Draw(img), ImageDraw.Draw(shadow)
    for text, cx in (("לפני", w * 0.25), ("אחרי", w * 0.75)):
        shown = text if RTL_OK else get_display(text)
        lw = td.textlength(shown, font=font, **kw)
        x, y = cx - lw / 2, h * 0.8
        sd.text((x + 3, y + 4), shown, font=font, fill=(0, 0, 0, 210), **kw)
        td.text((x, y), shown, font=font, fill=(255, 255, 255, 255), **kw)
    Image.alpha_composite(shadow.filter(ImageFilter.GaussianBlur(7)), img).save(out)
    return out
