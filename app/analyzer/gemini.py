"""Gemini implementation. Native video input (frames + audio) with a strict JSON response schema."""
from __future__ import annotations

import logging
import time
from pathlib import Path

from google import genai
from google.genai import types

from ..config import settings
from ..models import GeminiClipResult, GeminiPhotoResult, HookResult, MediaInfo
from .base import VideoAnalyzer
from .prompts import HOOK_PROMPT, PHOTO_PROMPT, VIDEO_PROMPT

log = logging.getLogger(__name__)

INLINE_LIMIT = 15 * 1024 * 1024  # under this, skip the Files API round-trip


class GeminiAnalyzer(VideoAnalyzer):
    def __init__(self, api_key: str | None = None, model: str | None = None):
        key = api_key or settings.gemini_api_key
        if not key:
            raise RuntimeError("GEMINI_API_KEY is not set (see .env.example)")
        self.client = genai.Client(api_key=key)
        self.model = model or settings.gemini_model
        self.name = f"gemini:{self.model}"
        self.tokens_in = 0
        self.tokens_out = 0

    # ---------- helpers ----------

    def _config(self, schema, temperature: float = 0.2, media_low: bool = True) -> types.GenerateContentConfig:
        kw = dict(response_mime_type="application/json", response_schema=schema, temperature=temperature)
        if media_low:
            kw["media_resolution"] = types.MediaResolution.MEDIA_RESOLUTION_LOW
        return types.GenerateContentConfig(**kw)

    def _call(self, contents, schema, **kw):
        last = None
        for attempt in range(3):
            try:
                resp = self.client.models.generate_content(model=self.model, contents=contents,
                                                           config=self._config(schema, **kw))
                u = resp.usage_metadata
                if u:
                    self.tokens_in += u.prompt_token_count or 0
                    self.tokens_out += (u.candidates_token_count or 0) + (u.thoughts_token_count or 0)
                parsed = resp.parsed
                return parsed if isinstance(parsed, schema) else schema.model_validate_json(resp.text)
            except Exception as e:  # retry transient errors / malformed JSON
                last = e
                log.warning("gemini call failed (attempt %d): %s", attempt + 1, e)
                time.sleep(2 * (attempt + 1))
        raise RuntimeError(f"Gemini failed after retries: {last}")

    def _video_part(self, proxy: Path) -> tuple[types.Part, str | None]:
        meta = types.VideoMetadata(fps=settings.analysis_fps)
        if proxy.stat().st_size <= INLINE_LIMIT:
            return types.Part(inline_data=types.Blob(data=proxy.read_bytes(), mime_type="video/mp4"),
                              video_metadata=meta), None
        f = self.client.files.upload(file=str(proxy))
        while f.state and f.state.name == "PROCESSING":
            time.sleep(2)
            f = self.client.files.get(name=f.name)
        if f.state and f.state.name == "FAILED":
            raise RuntimeError("Gemini could not process the video file")
        return types.Part(file_data=types.FileData(file_uri=f.uri, mime_type=f.mime_type), video_metadata=meta), f.name

    # ---------- interface ----------

    def analyze_video(self, info: MediaInfo, proxy: Path) -> GeminiClipResult:
        part, uploaded = self._video_part(proxy)
        try:
            prompt = VIDEO_PROMPT + f"\nThe clip is {info.duration:.1f} seconds long."
            return self._call([part, prompt], GeminiClipResult)
        finally:
            if uploaded:
                try:
                    self.client.files.delete(name=uploaded)
                except Exception:
                    pass

    def analyze_photo(self, info: MediaInfo, proxy: Path) -> GeminiPhotoResult:
        part = types.Part.from_bytes(data=proxy.read_bytes(), mime_type="image/jpeg")
        return self._call([part, PHOTO_PROMPT], GeminiPhotoResult)

    def suggest_hooks(self, summaries: list[str], style_name: str) -> HookResult:
        text = HOOK_PROMPT.format(style=style_name, summaries="\n".join(f"- {s}" for s in summaries if s))
        return self._call([text], HookResult, temperature=0.9, media_low=False)
