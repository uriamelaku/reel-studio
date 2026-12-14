"""Trending sounds: storage + matching.

Why no audio files: trending songs are licensed, so we never embed them. We store title/artist/BPM,
cut the video on that BPM grid, and Aviya adds the sound inside TikTok/Instagram.

Weekly update: paste the week's list in the app (Trends screen), one `title - artist` per line; BPM and
genre are optional. Missing BPMs are measured from each song's official 30 s preview (app/music.py),
in the background. Or `python -m app.cli trends-import week.csv` (columns: title,artist,bpm,genre,energy)."""
from __future__ import annotations

import csv
import json
import logging
import threading
from datetime import date
from pathlib import Path

from pydantic import BaseModel

from .config import settings
from .models import SongSuggestion
from .planner import Style

# From Aviya's questionnaire: hip-hop, trending pop, calm instrumental, international, afrobeat
DEFAULT_TASTE = ["hiphop", "pop", "calm", "afrobeat", "international"]


log = logging.getLogger(__name__)
_resolving = threading.Lock()


class Trend(BaseModel):
    title: str
    artist: str
    bpm: float = 0.0     # 0 = not measured yet
    genre: str = "pop"
    energy: str = "mid"


def load_trends(path: Path | None = None) -> list[Trend]:
    p = path or settings.trends_file
    if not p.exists():
        return []
    return [Trend.model_validate(s) for s in json.loads(p.read_text(encoding="utf-8")).get("songs", [])]


def save_trends(songs: list[Trend], out: Path | None = None) -> int:
    (out or settings.trends_file).write_text(json.dumps(
        {"week": date.today().isoformat(), "songs": [s.model_dump() for s in songs]}, ensure_ascii=False, indent=2), encoding="utf-8")
    return len(songs)


def import_csv(csv_path: Path, out: Path | None = None) -> int:
    with open(csv_path, newline="", encoding="utf-8") as f:
        songs = [Trend(title=r["title"], artist=r["artist"], bpm=float(r["bpm"]), genre=r["genre"].strip().lower(),
                       energy=(r.get("energy") or "mid").strip().lower()) for r in csv.DictReader(f)]
    return save_trends(songs, out)


def parse_lines(text: str) -> tuple[list[Trend], list[str]]:
    """One song per line: `title - artist [- bpm] [- genre]` (commas work too). Returns (songs, bad lines)."""
    songs, bad = [], []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        parts = [p.strip() for p in (line.split(" - ") if " - " in line else line.split(","))]
        try:
            title, artist = parts[0], parts[1]
            rest = parts[2:]
            bpm = float(rest.pop(0)) if rest and rest[0].replace(".", "", 1).isdigit() else 0.0
            genre = (rest[0] if rest else "pop").lower()
            if not title or not artist or (bpm and not 50 <= bpm <= 200):
                raise ValueError
            songs.append(Trend(title=title, artist=artist, bpm=bpm, genre=genre))
        except (IndexError, ValueError):
            bad.append(line)
    return songs, bad


def week_label() -> str:
    p = settings.trends_file
    return json.loads(p.read_text(encoding="utf-8")).get("week", "") if p.exists() else ""


def _bpm_fit(song_bpm: float, target: float) -> float:
    """Distance in BPM, allowing half/double time (a 140 trap beat cuts fine at 70 or 140)."""
    return min(abs(song_bpm * k - target) for k in (0.5, 1.0, 2.0))


def suggest(style: Style, target_bpm: float, n: int = 5, taste: list[str] | None = None) -> list[SongSuggestion]:
    taste = taste or DEFAULT_TASTE

    def rank(s: Trend) -> float:
        fit = _bpm_fit(s.bpm, target_bpm) if s.bpm else 25.0  # unmeasured songs go after good fits
        return fit - (6 if s.genre in taste else 0)
    return [SongSuggestion(title=s.title, artist=s.artist, bpm=s.bpm, genre=s.genre,
                           why=f"BPM {s.bpm:.0f} מתאים לקצב החיתוכים ({target_bpm:.0f})" if s.bpm else "")
            for s in sorted(load_trends(), key=rank)[:n]]


def resolve_missing_bpm() -> int:
    """Measure BPM for songs that have none, from their preview. Runs in the background; safe to call often."""
    if not _resolving.acquire(blocking=False):
        return 0
    try:
        from .music import estimate_bpm, find_preview
        songs, done = load_trends(), 0
        for s in songs:
            if s.bpm:
                continue
            pv = find_preview(s.title, s.artist)
            bpm = estimate_bpm(pv.url) if pv else None
            if bpm:
                s.bpm, done = bpm, done + 1
        if done:
            week = week_label() or date.today().isoformat()
            settings.trends_file.write_text(json.dumps({"week": week, "songs": [s.model_dump() for s in songs]},
                                                       ensure_ascii=False, indent=2), encoding="utf-8")
            log.info("measured BPM for %d trending songs", done)
        return done
    finally:
        _resolving.release()
