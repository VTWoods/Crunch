from __future__ import annotations

import os
from pathlib import Path


class Settings:
    """Runtime configuration loaded from environment variables."""

    def __init__(self) -> None:
        default_data = Path(__file__).resolve().parent.parent / "data"
        self.data_dir = Path(os.getenv("CRUNCH_DATA_DIR", str(default_data))).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.uploads_dir = self.data_dir / "uploads"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)

        default_db = f"sqlite:///{self.data_dir / 'crunch.db'}"
        self.database_url = os.getenv("DATABASE_URL", default_db)

        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.getenv("GEMINI_MODEL", "gemini-3.5-flash-lite").strip()

        default_dist = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
        self.frontend_dist_dir = Path(
            os.getenv("FRONTEND_DIST_DIR", str(default_dist))
        ).resolve()

        cors_raw = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
        self.cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]


settings = Settings()
