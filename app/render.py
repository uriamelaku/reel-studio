"""EDL -> vertical 1080x1920 mp4 (one file per reel, one per slide for stories), plus a cover image
and a small thumbnail per cut for the editor.

Each cut is rendered to an identical intermediate (same size/fps/codec), concatenated without
re-encoding, then the hook text and a silent audio track are added. No music on purpose: the
trending sound is added inside TikTok/Instagram (licensing); the cuts already sit on its beat grid."""
from __future__ import annotations

import shutil
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from PIL import Image

from .config import settings
from .effects import filters_for
from .models import EDL, Cut, MediaInfo
from .signals import run
from .text_overlay import render_split_labels, render_text_png


@dataclass
class RenderOutput:
    files: list[str]
    thumbs: list[str] = field(default_factory=list)
    cover: Optional[str] = None


# ---------- one cut ----------

def _cover_crop(cx: float, cy: float, W: int, H: int, zoom: float = 1.0) -> str:
    ar, sw, sh = W / H, round(W * zoom), round(H * zoom)
    return (f"scale=w='if(gt(a,{ar:.5f}),-2,{sw})':h='if(gt(a,{ar:.5f}),{sh},-2)',"
            f"crop={W}:{H}:x='min(max({cx:.3f}*iw-ow/2,0),iw-ow)':y='min(max({cy:.3f}*ih-oh/2,0),ih-oh)'")


def _blur_chain(cut: Cut) -> tuple[str, str]:
    """Blur face regions in source coordinates (before any crop), so boxes line up exactly."""
    parts, label = [], "0:v"
    for i, b in enumerate(cut.blur):
        region = f"w=iw*{b.w:.4f}:h=ih*{b.h:.4f}:x=iw*{b.x:.4f}:y=ih*{b.y:.4f}"
        parts.append(f"[{label}]split=2[m{i}][r{i}];[r{i}]crop={region},boxblur=lr='min(w\\,h)/4':lp=4:cr='min(cw\\,ch)/4':cp=4[b{i}];"
                     f"[m{i}][b{i}]overlay=x=main_w*{b.x:.4f}:y=main_h*{b.y:.4f}[s{i}]")
        label = f"s{i}"
    return ";".join(parts), label


def _cut_graph(cut: Cut, W: int, H: int, fps: int) -> str:
    pre, label = _blur_chain(cut)
    cx, cy = cut.crop_center
    f = []
    if cut.split is not None:
        return _split_graph(cut, W, H, fps)
    if cut.kind == "video":
        f += [f"setpts=(PTS-STARTPTS)/{cut.speed:.4f}", _cover_crop(cx, cy, W, H, cut.zoom)]
    else:  # photo: gentle pan so a still feels alive
        d, ar = max(cut.out_dur, 0.1), W / H
        f += [f"scale=w='if(gt(a,{ar:.5f}),-2,{round(W * 1.12)})':h='if(gt(a,{ar:.5f}),{round(H * 1.12)},-2)'",
              f"crop={W}:{H}:x='(iw-ow)*(0.5+0.35*(t/{d:.3f}-0.5))':y='(ih-oh)*{cy:.3f}'"]
    if cut.bw:
        f.append("hue=s=0")
    f += filters_for(cut, W, H)
    f += [f"fps={fps},setsar=1,format=yuv420p", "tpad=stop_mode=clone:stop_duration=2"]
    main = f"[{label}]" + ",".join(f) + "[v]"
    return f"{pre};{main}" if pre else main


def _split_graph(cut: Cut, W: int, H: int, fps: int) -> str:
    """Before (left, black and white) | after (right), each cropped around the face, labels on top."""
    hw = W // 2
    sides = []
    for i, (kind, dur, (cx, cy), bw) in enumerate([(cut.kind, cut.src_dur, cut.crop_center, True),
                                                    (cut.split.kind, cut.split.src_dur, cut.split.crop_center, False)]):
        speed = dur / cut.out_dur if kind == "video" and cut.out_dur else 1.0
        chain = ([f"setpts=(PTS-STARTPTS)/{speed:.4f}"] if kind == "video" else []) + [_cover_crop(cx, cy, hw, H)]
        if bw:
            chain.append("hue=s=0")
        chain += [f"fps={fps},setsar=1,format=yuv420p", "tpad=stop_mode=clone:stop_duration=2"]
        sides.append(f"[{i}:v]" + ",".join(chain) + f"[s{i}]")
    tail = [f"drawbox=x={hw - 3}:y=0:w=6:h={H}:color=white@0.9:t=fill"]
    tail += filters_for(cut, W, H)
    return ";".join(sides) + f";[s0][s1]hstack=inputs=2,{','.join(tail)}[st];[st][2:v]overlay=0:0[v]"


def _input(kind: str, path: str, start: float, dur: float, out_dur: float) -> list[str]:
    if kind == "photo":
        return ["-loop", "1", "-t", f"{out_dur + 0.5:.3f}", "-i", path]
    return ["-ss", f"{start:.3f}", "-t", f"{dur:.3f}", "-i", path]


def render_cut(cut: Cut, info: MediaInfo, out: Path, media: Optional[dict[str, MediaInfo]] = None) -> Path:
    W, H, fps = settings.out_w, settings.out_h, settings.out_fps
    inp = _input(cut.kind, info.path, cut.src_start, cut.src_dur, cut.out_dur)
    if cut.split is not None:
        other = (media or {})[cut.split.media_id]
        labels = out.with_suffix(".labels.png")
        render_split_labels(labels, W, H)
        inp += _input(cut.split.kind, other.path, cut.split.src_start, cut.split.src_dur, cut.out_dur)
        inp += ["-loop", "1", "-t", f"{cut.out_dur + 0.5:.3f}", "-i", str(labels)]
    run(["ffmpeg", "-y", "-v", "error", *inp, "-filter_complex", _cut_graph(cut, W, H, fps), "-map", "[v]",
         "-an", "-t", f"{cut.out_dur:.3f}", "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
         "-r", str(fps), str(out)])
    return out


def _frame(video: Path, t: float, out: Path, width: Optional[int] = None) -> Path:
    vf = ["-vf", f"scale={width}:-2"] if width else []
    run(["ffmpeg", "-y", "-v", "error", "-ss", f"{max(t, 0):.3f}", "-i", str(video), "-frames:v", "1", *vf,
         "-q:v", "3", str(out)])
    return out


# ---------- one output file ----------

def _assemble(parts: list[Path], cuts: list[Cut], out: Path, work: Path, hook_png: Optional[Path],
              hook_dur: float, music: Optional[Path]) -> None:
    lst = work / f"{out.stem}.txt"
    lst.write_text("".join(f"file '{p.resolve().as_posix()}'\n" for p in parts), encoding="utf-8")
    joined = work / f"{out.stem}_joined.mp4"
    run(["ffmpeg", "-y", "-v", "error", "-f", "concat", "-safe", "0", "-i", str(lst), "-c", "copy", str(joined)])

    total = sum(c.out_dur for c in cuts)
    cmd, graph, vmap, ai = ["ffmpeg", "-y", "-v", "error", "-i", str(joined)], [], "0:v", 1
    if hook_png:
        hd = min(hook_dur, total)
        cmd += ["-loop", "1", "-t", f"{hd:.3f}", "-i", str(hook_png)]
        graph += [f"[1:v]format=rgba,fade=in:st=0:d=0.2:alpha=1,fade=out:st={max(hd - 0.3, 0):.3f}:d=0.3:alpha=1[t]",
                  "[0:v][t]overlay=0:0:eof_action=pass[v]"]
        vmap, ai = "[v]", 2
    if music:
        cmd += ["-i", str(music)]
        graph.append(f"[{ai}:a]atrim=0:{total:.3f},afade=t=out:st={max(total - 1, 0):.3f}:d=1[a]")
    else:  # silent track: some apps reject video-only uploads
        cmd += ["-f", "lavfi", "-t", f"{total:.3f}", "-i", "anullsrc=r=44100:cl=stereo"]
        graph.append(f"[{ai}:a]anull[a]")
    tmp = out.with_suffix(".tmp.mp4")
    run(cmd + ["-filter_complex", ";".join(graph), "-map", vmap, "-map", "[a]",
               "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
               "-c:a", "aac", "-b:a", "128k", "-t", f"{total:.3f}", "-movflags", "+faststart", str(tmp)])
    tmp.replace(out)  # atomic: the UI never sees a half-written file


def _cover(parts: list[Path], cuts: list[Cut], hook_png: Optional[Path], out: Path, work: Path) -> Path:
    """Strongest frame (the reveal) with the hook text on top."""
    i = next((k for k, c in enumerate(cuts) if c.role == "reveal"), len(cuts) - 1)
    frame = _frame(parts[i], cuts[i].out_dur * 0.6, work / "cover_frame.jpg")
    img = Image.open(frame).convert("RGBA")
    if hook_png:
        img = Image.alpha_composite(img, Image.open(hook_png).convert("RGBA").resize(img.size))
    img.convert("RGB").save(out, quality=90)
    return out


def render(edl: EDL, media: dict[str, MediaInfo], out_dir: Path, name: str, work: Path,
           music: Optional[Path] = None) -> RenderOutput:
    """Render an EDL to out_dir/<name>.mp4 (stories: <name>_s1.mp4, <name>_s2.mp4, ...)."""
    work.mkdir(parents=True, exist_ok=True)
    (out_dir / "thumbs").mkdir(parents=True, exist_ok=True)
    parts = [work / f"cut_{i:02d}.mp4" for i in range(len(edl.cuts))]
    with ThreadPoolExecutor(max_workers=2) as ex:
        list(ex.map(lambda p: render_cut(p[0], media[p[0].media_id], p[1], media), zip(edl.cuts, parts)))

    hook_png = render_text_png(edl.hook_text, work / "hook.png") if edl.hook_text else None
    files, start = [], 0
    for k, slide in enumerate(edl.slides()):
        fname = f"{name}.mp4" if edl.format != "story" else f"{name}_s{k + 1}.mp4"
        _assemble(parts[start:start + len(slide)], slide, out_dir / fname, work,
                  hook_png if k == 0 else None, edl.hook_dur, music)
        files.append(fname)
        start += len(slide)

    thumbs = []
    for i, (p, c) in enumerate(zip(parts, edl.cuts)):
        t = f"thumbs/{name}_c{i:02d}.jpg"
        _frame(p, c.out_dur / 2, out_dir / t, width=180)
        thumbs.append(t)
    cover = f"{name}_cover.jpg"
    _cover(parts, edl.cuts, hook_png, out_dir / cover, work)
    shutil.rmtree(work, ignore_errors=True)
    return RenderOutput(files=files, thumbs=thumbs, cover=cover)
