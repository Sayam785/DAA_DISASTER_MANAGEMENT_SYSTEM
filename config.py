"""Environment configuration for ResQFlow Production Edition (zero hardcoded passwords)."""

from __future__ import annotations

import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent


def _load_dotenv(env_path: Path) -> None:
    if not env_path.is_file():
        return
    for raw in env_path.read_text(encoding="utf-8", errors="ignore").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key, val = key.strip(), val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_dotenv(BASE_DIR / ".env")


def _env_bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    return default if raw is None else raw.strip().lower() in ("1", "true", "yes", "on")


class Settings:
    DB_PATH: Path = Path(os.getenv("RESQFLOW_DB_PATH", str(BASE_DIR / "resqflow.db")))
    SCHEMA_PATH: Path = BASE_DIR / "schema.sql"
    UPLOAD_DIR: Path = Path(os.getenv("RESQFLOW_UPLOAD_DIR", str(BASE_DIR / "uploads")))
    FRONTEND_DIR: Path = BASE_DIR / "frontend"

    FLASK_SECRET_KEY: str = os.getenv("FLASK_SECRET_KEY") or secrets.token_hex(32)
    FLASK_HOST: str = os.getenv("FLASK_HOST", "127.0.0.1")
    FLASK_PORT: int = int(os.getenv("FLASK_PORT", "5000"))
    FLASK_DEBUG: bool = _env_bool("FLASK_DEBUG", False)
    SESSION_COOKIE_SECURE: bool = _env_bool("SESSION_COOKIE_SECURE", False)

    MAX_UPLOAD_MB: int = max(1, min(20, int(os.getenv("MAX_UPLOAD_MB", "5"))))
    MAX_CONTENT_LENGTH: int = (MAX_UPLOAD_MB * 3 + 2) * 1024 * 1024
    LOGIN_RATE_LIMIT_MAX: int = max(3, int(os.getenv("LOGIN_RATE_LIMIT_MAX", "8")))
    LOGIN_RATE_LIMIT_WINDOW_S: float = max(10.0, float(os.getenv("LOGIN_RATE_LIMIT_WINDOW_S", "60")))
    MIN_PASSWORD_LEN: int = max(6, int(os.getenv("MIN_CITIZEN_PASSWORD_LEN", "8")))
