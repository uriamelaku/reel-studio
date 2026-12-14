"""HTTP API + the web app. Single user, password protected, no database: each project is a folder
with status.json, inputs, the cached analysis and the outputs. Projects (and raw footage) are deleted
after RETENTION_DAYS; the originals stay in her gallery anyway."""
from __future__ import annotations

import hashlib
import hmac
import json
import logging
import re
import secrets
import shutil
import threading
import time
import uuid
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Optional

from fastapi import Depends, FastAPI, File, HTTPException, Request, Response, UploadFile
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import music, trends
from .analyzer import get_analyzer
from .cli import VIDEO_EXT
from .config import settings
from .models import EditOps, Prepared, ProjectResult
from .pipeline import edit, generate, load_result, prepare
from .planner import PlanError, load_styles
from .signals import PHOTO_EXT

log = logging.getLogger("api")
jobs = ThreadPoolExecutor(max_workers=1)  # one job at a time: small server, predictable memory

MAX_FILES, MAX_FILE_MB = 40, 800
COOKIE = "rs_session"
_ID = re.compile(r"^[0-9a-f]{32}$")
_FILE = re.compile(r"^(thumbs/)?[A-Za-z0-9_]+\.(mp4|jpg)$")


def cleanup() -> None:
    """Projects expire after RETENTION_DAYS; cached analyses after 30 days without use."""
    now = time.time()
    if settings.data_dir.exists():
        for d in settings.data_dir.iterdir():
            if d.is_dir() and d.stat().st_mtime < now - settings.retention_days * 86400:
                shutil.rmtree(d, ignore_errors=True)
    cache = settings.cache_dir / "analysis"
    if cache.exists():
        for f in cache.rglob("*.json"):
            if f.stat().st_mtime < now - 30 * 86400:
                f.unlink(missing_ok=True)


@asynccontextmanager
async def lifespan(_app):
    settings.data_dir.mkdir(parents=True, exist_ok=True)
    cleanup()
    threading.Thread(target=trends.resolve_missing_bpm, daemon=True).start()
    threading.Thread(target=music.library, daemon=True).start()  # warm the library BPM cache
    yield


app = FastAPI(title="Reel Studio", lifespan=lifespan)


# ---------- auth ----------

def _session_token() -> str:
    # the cookie holds a derived token, never the password itself
    return hmac.new(settings.app_password.encode(), b"reel-studio-session", hashlib.sha256).hexdigest()


def require_auth(request: Request) -> None:
    if not settings.app_password:
        raise HTTPException(503, "APP_PASSWORD is not configured on the server")
    cookie = request.cookies.get(COOKIE, "")
    bearer = request.headers.get("authorization", "").removeprefix("Bearer ").strip()
    ok = (cookie and secrets.compare_digest(cookie, _session_token())) or \
         (bearer and secrets.compare_digest(bearer, settings.app_password))
    if not ok:
        raise HTTPException(401, "unauthorized")


auth = [Depends(require_auth)]


class Login(BaseModel):
    password: str


@app.post("/api/login")
def login(body: Login, request: Request, response: Response):
    if not settings.app_password or not secrets.compare_digest(body.password, settings.app_password):
        time.sleep(1)
        raise HTTPException(401, "wrong password")
    response.set_cookie(COOKIE, _session_token(), httponly=True, secure=request.url.scheme == "https",
                        samesite="lax", max_age=60 * 60 * 24 * 90)
    return {"ok": True}


@app.get("/api/health")
def health():
    return {"ok": True}


@app.get("/api/me", dependencies=auth)
def me():
    return {"ok": True}


# ---------- project folder helpers ----------

def project_dir(pid: str) -> Path:
    if not _ID.match(pid):
        raise HTTPException(404)
    d = settings.data_dir / pid
    if not (d / "status.json").exists():
        raise HTTPException(404, "project not found")
    return d


def read_status(d: Path) -> dict:
    return json.loads((d / "status.json").read_text(encoding="utf-8"))


def write_status(d: Path, **kw) -> None:
    f = d / "status.json"
    cur = json.loads(f.read_text(encoding="utf-8")) if f.exists() else {}
    cur.update(kw, updated=time.time())
    tmp = f.with_suffix(".tmp")
    tmp.write_text(json.dumps(cur, ensure_ascii=False), encoding="utf-8")
    tmp.replace(f)


def public_result(pid: str, r: ProjectResult) -> dict:
    """Result for the UI: file names become authenticated URLs (with a version to bust caches)."""
    out = r.model_dump(mode="json")
    for v in out["variants"]:
        q = f"?v={v['version']}"
        url = lambda name: f"/api/projects/{pid}/files/{name}{q}"  # noqa: E731
        v["urls"] = [url(f) for f in v.pop("files")]
        v["cover_url"] = url(v.pop("cover")) if v.get("cover") else None
        v["thumb_urls"] = [url(t) for t in v.pop("thumbs")]
    return out


def _busy(d: Path) -> bool:
    return read_status(d).get("state") in ("queued", "running", "editing")


# ---------- endpoints ----------

@app.get("/api/styles", dependencies=auth)
def styles():
    return [{"id": s.id, "name": s.name_he, "description": s.description_he, "format": s.format}
            for s in load_styles().values()]


@app.get("/api/projects", dependencies=auth)
def list_projects():
    items = []
    for d in settings.data_dir.iterdir() if settings.data_dir.exists() else []:
        if not (_ID.match(d.name) and (d / "status.json").exists()):
            continue
        st = read_status(d)
        r = load_result(d / "work")
        first = r.variants[0] if r and r.variants else None
        items.append({"id": d.name, "created": st.get("created", 0), "state": st.get("state"),
                      "files": st.get("files", 0), "style_id": r.style_id if r else None,
                      "variants": len(r.variants) if r else 0,
                      "cover_url": f"/api/projects/{d.name}/files/{first.cover}?v={first.version}"
                      if first and first.cover else None})
    return sorted(items, key=lambda x: x["created"], reverse=True)


@app.post("/api/projects", dependencies=auth)
async def create_project(files: list[UploadFile] = File(...)):
    if not files or len(files) > MAX_FILES:
        raise HTTPException(400, f"send 1-{MAX_FILES} files")
    pid = uuid.uuid4().hex
    d = settings.data_dir / pid
    (d / "input").mkdir(parents=True)
    saved = 0
    for i, f in enumerate(files):
        ext = Path(f.filename or "").suffix.lower()
        if ext not in VIDEO_EXT | PHOTO_EXT:
            continue
        dest = d / "input" / f"{i:03d}{ext}"  # never trust client filenames
        size = 0
        with open(dest, "wb") as out:
            while chunk := await f.read(1 << 20):
                size += len(chunk)
                if size > MAX_FILE_MB << 20:
                    shutil.rmtree(d, ignore_errors=True)
                    raise HTTPException(413, f"file too large (max {MAX_FILE_MB} MB)")
                out.write(chunk)
        saved += 1
    if not saved:
        shutil.rmtree(d, ignore_errors=True)
        raise HTTPException(400, "no supported videos or photos")
    write_status(d, state="uploaded", files=saved, created=time.time())
    return {"id": pid, "files": saved}


# ---------- chunked upload: each request stays small (tunnels and proxies cap a request at ~100 MB) ----------

CHUNK_MAX = 32 << 20


@app.post("/api/projects/new", dependencies=auth)
def new_project():
    pid = uuid.uuid4().hex
    d = settings.data_dir / pid
    (d / "input").mkdir(parents=True)
    write_status(d, state="uploading", files=0, created=time.time())
    return {"id": pid}


@app.put("/api/projects/{pid}/upload", dependencies=auth)
async def upload_chunk(pid: str, request: Request, index: int, name: str, offset: int = 0):
    """Append one chunk of file number `index`. `offset` must equal the bytes already stored, so a
    retried or out-of-order chunk can never corrupt a file; on mismatch the reply says where to resume."""
    d = project_dir(pid)
    ext = Path(name).suffix.lower()
    if ext not in VIDEO_EXT | PHOTO_EXT or not 0 <= index < MAX_FILES:
        raise HTTPException(400, "unsupported file")
    dest = d / "input" / f"{index:03d}{ext}"
    have = dest.stat().st_size if dest.exists() else 0
    if offset != have:
        raise HTTPException(409, detail={"resume_at": have})
    size = 0
    with open(dest, "ab") as out:
        async for chunk in request.stream():
            size += len(chunk)
            if size > CHUNK_MAX or have + size > MAX_FILE_MB << 20:
                raise HTTPException(413, f"file too large (max {MAX_FILE_MB} MB)")
            out.write(chunk)
    return {"stored": have + size}


@app.post("/api/projects/{pid}/finish", dependencies=auth)
def finish_upload(pid: str):
    d = project_dir(pid)
    files = [f for f in (d / "input").iterdir() if f.stat().st_size > 0]
    if not files:
        raise HTTPException(400, "no supported videos or photos")
    write_status(d, state="uploaded", files=len(files))
    return {"id": pid, "files": len(files)}


class GenerateReq(BaseModel):
    style_id: str = "before_after_beat"
    privacy: bool = False
    hook: bool = True
    variants: int = 3
    bpm: Optional[float] = None
    length: str = "mix"  # mix | short | medium | long


def _generate_job(d: Path, req: GenerateReq) -> None:
    progress = lambda s, p: write_status(d, state="running", step=s, progress=round(p, 2))  # noqa: E731
    try:
        prep = prepare(sorted((d / "input").iterdir()), d / "work", get_analyzer(), progress=progress)
        res = generate(prep, req.style_id, d / "work", variants=max(1, min(req.variants, 3)),
                       privacy=req.privacy, bpm=req.bpm, hook=req.hook,
                       length=req.length if req.length in ("mix", "short", "medium", "long") else "mix",
                       progress=progress)
        write_status(d, state="done", progress=1.0, step="done")
        log.info("project %s: %d variants", d.name, len(res.variants))
    except Exception as e:
        log.exception("generate failed")
        write_status(d, state="error", error=str(e))
    finally:
        cleanup()


@app.post("/api/projects/{pid}/generate", dependencies=auth)
def start_generate(pid: str, req: GenerateReq):
    d = project_dir(pid)
    if req.style_id not in load_styles():
        raise HTTPException(400, "unknown style")
    if _busy(d):
        raise HTTPException(409, "עוד עובדת על השינוי הקודם, רגע…")
    if read_status(d).get("state") == "uploading":
        raise HTTPException(409, "ההעלאה עוד לא הסתיימה")
    write_status(d, state="queued", progress=0.0, step="", error=None)
    jobs.submit(_generate_job, d, req)
    return {"ok": True}


@app.get("/api/projects/{pid}", dependencies=auth)
def status(pid: str):
    d = project_dir(pid)
    st = read_status(d)
    r = load_result(d / "work")
    st["result"] = public_result(pid, r) if r else None
    return st


def _edit_job(d: Path, n: int, ops: EditOps) -> None:
    try:
        prep = Prepared.model_validate_json((d / "work" / "prepared.json").read_text(encoding="utf-8"))
        edit(prep, load_result(d / "work"), n, ops, d / "work")
        write_status(d, state="done", editing=None, error=None)
    except PlanError as e:  # an expected "can't do that": show it, keep the current video
        write_status(d, state="done", editing=None, error=str(e))
    except Exception as e:
        log.exception("edit failed")
        write_status(d, state="done", editing=None, error=f"edit failed: {e}")


@app.post("/api/projects/{pid}/variants/{n}/edit", dependencies=auth)
def start_edit(pid: str, n: int, ops: EditOps):
    d = project_dir(pid)
    if _busy(d):
        raise HTTPException(409, "עוד עובדת על השינוי הקודם, רגע…")
    r = load_result(d / "work")
    if not r or not any(v.index == n for v in r.variants):
        raise HTTPException(404, "no such variant")
    write_status(d, state="editing", editing=n, error=None)
    jobs.submit(_edit_job, d, n, ops)
    return {"ok": True}


@app.get("/api/projects/{pid}/files/{name:path}", dependencies=auth)
def project_file(pid: str, name: str):
    if not _FILE.match(name):
        raise HTTPException(404)
    f = project_dir(pid) / "work" / "out" / name
    if not f.exists():
        raise HTTPException(404)
    return FileResponse(f, media_type="video/mp4" if f.suffix == ".mp4" else "image/jpeg")


@app.delete("/api/projects/{pid}", dependencies=auth)
def delete(pid: str):
    shutil.rmtree(project_dir(pid), ignore_errors=True)
    return {"ok": True}


# ---------- trending sounds ----------

@app.get("/api/trends", dependencies=auth)
def get_trends():
    return {"week": trends.week_label(), "songs": [s.model_dump() for s in trends.load_trends()]}


class TrendsReq(BaseModel):
    text: str


@app.put("/api/trends", dependencies=auth)
def put_trends(body: TrendsReq):
    songs, bad = trends.parse_lines(body.text)
    if not songs:
        raise HTTPException(400, "no valid lines. format: title - artist - bpm - genre")
    trends.save_trends(songs)
    threading.Thread(target=trends.resolve_missing_bpm, daemon=True).start()
    return {"saved": len(songs), "bad_lines": bad}


# ---------- music ----------

@app.get("/api/music/preview", dependencies=auth)
def music_preview(title: str, artist: str = ""):
    pv = music.find_preview(title[:120], artist[:120])
    if not pv:
        raise HTTPException(404, "no preview")
    return pv.model_dump()


@app.get("/api/music/library", dependencies=auth)
def music_library():
    return [t.model_dump() for t in music.library()]


@app.get("/api/music/library/{track_id}", dependencies=auth)
def music_library_file(track_id: str):
    f = music.library_file(track_id)
    if not f:
        raise HTTPException(404)
    return FileResponse(f)


class MusicReq(BaseModel):
    track_id: str
    start: float = 0.0


@app.post("/api/projects/{pid}/variants/{n}/music", dependencies=auth)
def variant_with_music(pid: str, n: int, req: MusicReq):
    """Bake a LIBRARY track into a copy of the variant. Trending songs are preview-only (licensing)."""
    d = project_dir(pid)
    track = music.library_file(req.track_id)
    r = load_result(d / "work")
    v = next((x for x in r.variants if x.index == n), None) if r else None
    if not track or not v:
        raise HTTPException(404)
    out_dir = d / "work" / "out"
    urls = []
    for name in v.files:
        src = out_dir / name
        dst = out_dir / name.replace(".mp4", "_music.mp4")
        music.mix(src, track, dst, start=req.start)
        urls.append(f"/api/projects/{pid}/files/{dst.name}?t={int(time.time())}")
    return {"urls": urls}


# the phone/desktop UI (mounted last so /api/* wins)
app.mount("/", StaticFiles(directory=Path(__file__).parent / "static", html=True), name="ui")
