"""Command line for the spike and for local testing.

  python -m app.cli run ./footage --style before_after_beat            # real Gemini
  python -m app.cli run ./footage --style fast_process --fake          # offline, no cost
  python -m app.cli styles
  python -m app.cli trends-import week.csv
"""
from __future__ import annotations

import argparse
import logging
from pathlib import Path

from .analyzer import get_analyzer
from .pipeline import run_project
from .planner import load_styles
from .signals import PHOTO_EXT
from .trends import import_csv

VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".3gp"}


def main() -> None:
    ap = argparse.ArgumentParser(prog="reel-studio")
    sub = ap.add_subparsers(dest="cmd", required=True)

    r = sub.add_parser("run", help="edit a folder of footage")
    r.add_argument("folder", type=Path)
    r.add_argument("--style", default="before_after_beat")
    r.add_argument("--variants", type=int, default=3)
    r.add_argument("--privacy", action="store_true", help="no identifiable faces, close-ups only")
    r.add_argument("--bpm", type=float)
    r.add_argument("--no-hook", action="store_true")
    r.add_argument("--music", type=Path, help="optional royalty-free placeholder track")
    r.add_argument("--fake", action="store_true", help="offline analyzer, no API cost")
    r.add_argument("--out", type=Path, default=Path("out"))

    sub.add_parser("styles")
    t = sub.add_parser("trends-import")
    t.add_argument("csv", type=Path)

    a = ap.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")

    if a.cmd == "styles":
        for s in load_styles().values():
            print(f"{s.id:20s} {s.name_he}  ({s.bpm_range[0]:.0f}-{s.bpm_range[1]:.0f} BPM)")
        return
    if a.cmd == "trends-import":
        print(f"imported {import_csv(a.csv)} songs")
        return

    files = [p for p in sorted(a.folder.iterdir()) if p.suffix.lower() in VIDEO_EXT | PHOTO_EXT
             and ".decoded." not in p.name]
    if not files:
        raise SystemExit(f"no videos/photos in {a.folder}")
    res = run_project(files, a.style, a.out, get_analyzer(fake=a.fake), variants=a.variants, privacy=a.privacy,
                      bpm=a.bpm, hook=not a.no_hook, music=a.music,
                      progress=lambda s, p: print(f"[{p * 100:3.0f}%] {s}"))
    print()
    for v in res.variants:
        roles = " ".join(c.role for c in v.edl.cuts)
        print(f"variant {v.index}: {', '.join(v.files)}  {v.duration:.1f}s @ {v.edl.bpm:.0f} BPM  [{roles}]")
        print(f"   hook: {v.edl.hook_text or '-'}")
        print("   songs: " + "; ".join(f"{s.title} - {s.artist} ({s.bpm:.0f})" for s in v.songs))
    if res.caption:
        print(f"\ncaption: {res.caption}\n#" + " #".join(res.hashtags))
    for w in res.warnings:
        print("warning:", w)


if __name__ == "__main__":
    main()
