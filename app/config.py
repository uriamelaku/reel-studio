from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")


@dataclass(frozen=True)
class Settings:
    gemini_api_key: str = field(default_factory=lambda: os.getenv("GEMINI_API_KEY", ""))
    gemini_model: str = field(default_factory=lambda: os.getenv("GEMINI_MODEL", "gemini-3.8-flash"))
    app_password: str = field(default_factory=lambda: os.getenv("APP_PASSWORD", ""))
    data_dir: Path = field(default_factory=lambda: Path(os.getenv("DATA_DIR", ROOT / "data" / "projects")))
    retention_days: int = field(default_factory=lambda: int(os.getenv("RETENTION_DAYS", "7")))
    face_model_path: Path = field(
        default_factory=lambda: Path(os.getenv("FACE_MODEL_PATH", ROOT / "models" / "blaze_face_short_range.tflite"))
    )
    cache_dir_env: str = field(default_factory=lambda: os.getenv("CACHE_DIR", ""))
    styles_dir: Path = ROOT / "styles"
    trends_file: Path = ROOT / "data" / "trends.json"
    font_path: Path = ROOT / "assets" / "fonts" / "Heebo.ttf"

    # Output format
    out_w: int = 1080
    out_h: int = 1920
    out_fps: int = 30
    # Analysis proxy: short side in px, and frames/sec Gemini samples
    proxy_short_side: int = 480
    analysis_fps: float = 2.0


    @property
    def cache_dir(self) -> Path:
        return Path(self.cache_dir_env) if self.cache_dir_env else self.data_dir.parent / "cache"


settings = Settings()
