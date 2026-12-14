# Reel Studio

Turns a makeup artist's raw clips and photos into 2–3 ready-to-post vertical videos (Reels / TikTok),
cut on the beat of a trending song, with Hebrew hook text and caption suggestions.

```
files ──► probe + proxy + cheap signals ──► Gemini (labels only) ──► planner (JSON styles) ──► FFmpeg render
          ffprobe, PySceneDetect,           before / application /      deterministic EDL,         1080x1920 H.264,
          OpenCV sharpness, MediaPipe       close-ups / reveal /         beat grid, privacy,        Hebrew text via
          faces  (free, local)              reaction + scores (paid)     2-3 variants               Pillow+raqm
```

Design rules
- **The model only describes the footage.** Every timing decision is code (`app/planner.py`), so output is
  reproducible and a new trend is a new file in `styles/`, not new code.
- **No licensed music is embedded.** Videos export with a silent track; cuts sit on the BPM grid of a
  suggested trending sound that she adds inside TikTok/Instagram.
- **Provider-agnostic.** `app/analyzer/base.py::VideoAnalyzer` is the seam; `GeminiAnalyzer` and an offline
  `FakeAnalyzer` implement it.
- **No database.** Single user; each project is a folder with `status.json`. Raw footage is deleted after
  `RETENTION_DAYS`.

## Layout

| Path | What |
|---|---|
| `app/cache.py` | content-hash cache of analyses: a file is never sent to Gemini twice |
| `app/effects.py` | effect registry (`flash`, `punch`, `push_in`, `fade_out`); one function per effect |
| `app/faces.py` | which face regions to blur (background people always; everyone in privacy mode) |
| `app/signals.py` | ffprobe, analysis proxy, shot detection, sharpness/brightness/faces per 0.5 s |
| `app/analyzer/` | `VideoAnalyzer` interface, Gemini implementation (structured JSON output), fake, prompts |
| `app/planner.py` | style templates → EDL (beats, no reused footage, privacy, max length) + light edits: swap / shorter / longer |
| `app/render.py` | EDL → mp4 per reel / per story slide, face blur, effects, hook overlay, cover image, cut thumbnails |
| `app/text_overlay.py` | Hebrew text shaped with libraqm into a transparent PNG |
| `app/trends.py` | trending-sound list + BPM/taste matching (weekly refresh is phase 2) |
| `app/pipeline.py` | `prepare` (paid, cached) → `generate` (free) → `edit` (free) |
| `app/api.py` | FastAPI for the phone app, password + cookie session |
| `app/cli.py` | command line for the spike |
| `app/static/` | the web app (single HTML file, no build step), installable on a phone home screen |
| `styles/*.json` | `before_after_beat`, `fast_process`, `reveal_drama`, `stories` (3 separate slides) |

## Windows quick start

```powershell
powershell -ExecutionPolicy Bypass -File .\setup.ps1   # once: Python 3.12, FFmpeg, packages, tests, Gemini check
.\start.ps1                                             # the app in your browser (phone: same Wi-Fi)
.\run.ps1 C:\path\to\footage                            # command-line alternative
.\share.ps1                                             # a public https link for a phone (free Cloudflare quick tunnel)
```

`share.ps1` runs the app on this computer and gives a temporary `trycloudflare.com` link: no account, no cost,
the link changes on every run and works while the window is open. Uploads go in 24 MB chunks, so the tunnel's
100 MB-per-request cap doesn't matter. The app is password-protected (`APP_PASSWORD`).

## Run locally

Needs Python 3.11+, FFmpeg, and libraqm (for Hebrew text: `apt install libraqm0` / `brew install libraqm`).

```bash
pip install -r requirements.txt
cp .env.example .env        # put GEMINI_API_KEY and APP_PASSWORD in .env yourself
python -m pytest -q         # offline, no API cost

# the spike: a folder with one client's clips + photos
python -m app.cli run ~/footage/client1 --style before_after_beat --fake   # free dry run
python -m app.cli run ~/footage/client1 --style before_after_beat          # real Gemini
python -m app.cli run ~/footage/client1 --privacy                          # no identifiable faces
```

Outputs go to `out/out/variant_N.mp4`; `out/analysis.json` shows exactly what Gemini labelled, which is
the first thing to read when a cut looks wrong. The log prints token use and an approximate cost.

Face detection (privacy mode, face-centered vertical crop) needs the MediaPipe model; the Dockerfile
downloads it. Locally:

```bash
curl -L -o models/blaze_face_short_range.tflite \
  https://storage.googleapis.com/mediapipe-models/face_detector/blaze_face_short_range/float16/1/blaze_face_short_range.tflite
```

Without it the pipeline still runs and relies on Gemini's `face_fully_visible` flag.

## API

All routes except `/api/health` and `/api/login` need the session cookie or `Authorization: Bearer <APP_PASSWORD>`.

| Method | Route | |
|---|---|---|
| POST | `/api/login` | `{password}` → session cookie |
| GET | `/api/styles` | style list (Hebrew names) |
| POST | `/api/projects` | multipart `files[]` → `{id}` |
| POST | `/api/projects/{id}/generate` | `{style_id, privacy, hook, variants, bpm?}` → queued |
| GET | `/api/projects` | history: date, style, cover |
| GET | `/api/projects/{id}` | `state`, `step`, `progress`, `result` (variants with URLs, songs, hooks, caption, hashtags) |
| POST | `/api/projects/{id}/variants/{n}/edit` | `{hook_text?, bw?, swap?, length?}` → re-render that variant only |
| GET | `/api/projects/{id}/files/{name}` | videos, cover, thumbnails |
| GET/PUT | `/api/trends` | trending sounds; PUT `{text}` with one `title - artist - bpm - genre` per line |
| DELETE | `/api/projects/{id}` | remove now |

## Deploy (Render)

Docker web service from this repo, env vars `GEMINI_API_KEY`, `APP_PASSWORD`, `DATA_DIR=/var/data/projects`
with a small persistent disk mounted at `/var/data`. One job runs at a time by design.

## Extending

- **New edit style / trend:** add a JSON file to `styles/`. No code.
- **New effect:** one function in `app/effects.py` with `@effect("name")`, then use the name in a style.
- **Another video model:** implement `VideoAnalyzer` (3 methods) in `app/analyzer/`.

## Next

1. Run on real footage, tune prompts and style JSONs against her own edits.
2. Deploy (Render, Docker) so she can use it from her phone anywhere.
3. Automatic weekly trends; Hebrew subtitles (ivrit-ai Whisper) for the occasional talking video.

`assets/fonts/Heebo.ttf` is licensed under the SIL Open Font License.
