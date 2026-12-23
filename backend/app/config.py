from __future__ import annotations

import os
from pathlib import Path


class Settings:
    """Runtime configuration loaded from environment variables."""

    def __init__(self) -> None:
        container_data = Path("/data")
        fallback_data = (
            container_data
            if container_data.is_dir() and os.access(container_data, os.W_OK)
            else Path(__file__).resolve().parent.parent / "data"
        )
        raw_data_dir = os.getenv("CRUNCH_DATA_DIR", "").strip()
        self.data_dir = Path(raw_data_dir or str(fallback_data)).resolve()
        self.data_dir.mkdir(parents=True, exist_ok=True)

        self.uploads_dir = self.data_dir / "uploads"
        self.uploads_dir.mkdir(parents=True, exist_ok=True)
        self.photo_retention_days = max(
            0, int(os.getenv("CRUNCH_PHOTO_RETENTION_DAYS", "7").strip() or "7")
        )

        default_db = f"sqlite:///{self.data_dir / 'crunch.db'}"
        self.database_url = os.getenv("DATABASE_URL", "").strip() or default_db

        self.gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()
        self.gemini_model = os.getenv("GEMINI_MODEL", "").strip() or "gemini-3.5-flash-lite"

        self.google_health_client_id = os.getenv("GOOGLE_HEALTH_CLIENT_ID", "").strip()
        self.google_health_client_secret = os.getenv("GOOGLE_HEALTH_CLIENT_SECRET", "").strip()
        self.google_health_redirect_uri = os.getenv("GOOGLE_HEALTH_REDIRECT_URI", "").strip()
        self.google_health_sync_interval_minutes = max(
            0, int(os.getenv("GOOGLE_HEALTH_SYNC_INTERVAL_MINUTES", "60").strip() or "60")
        )

        # Reverse-proxy OAuth/SSO header auth (e.g. Caddy forward_auth with Tinyauth)
        # Modes: "proxy_optional" (dev/local fallback) or "proxy_required" (strict behind Caddy)
        self.auth_mode = os.getenv("CRUNCH_AUTH_MODE", "proxy_optional").strip().lower() or "proxy_optional"
        self.auth_logout_url = os.getenv("CRUNCH_AUTH_LOGOUT_URL", "").strip() or None

        # MCP (Model Context Protocol) StreamableHTTP endpoint config (/mcp)
        raw_mcp_hosts = os.getenv("MCP_ALLOWED_HOSTS", "")
        self.mcp_allowed_hosts = [
            host.strip() for host in raw_mcp_hosts.split(",") if host.strip()
        ]
        self.mcp_cf_access_team_domain = (
            os.getenv("MCP_CF_ACCESS_TEAM_DOMAIN", "")
            .strip()
            .removeprefix("https://")
            .removeprefix("http://")
            .rstrip("/")
        )
        self.mcp_cf_access_aud = os.getenv("MCP_CF_ACCESS_AUD", "").strip()
        self.mcp_default_user_email = (
            os.getenv("MCP_DEFAULT_USER_EMAIL", "").strip().lower() or None
        )

        default_dist = Path(__file__).resolve().parent.parent.parent / "frontend" / "dist"
        raw_dist = os.getenv("FRONTEND_DIST_DIR", "").strip()
        self.frontend_dist_dir = Path(raw_dist or str(default_dist)).resolve()

        cors_raw = os.getenv("CORS_ORIGINS", "http://localhost:5173,http://127.0.0.1:5173")
        self.cors_origins = [o.strip() for o in cors_raw.split(",") if o.strip()]


settings = Settings()
