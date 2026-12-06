"""Gateway configuration, loaded from env at app creation."""
from __future__ import annotations

from datetime import timedelta
from os import environ
from typing import Mapping


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    try:
        return int(env.get(name, str(default)))
    except ValueError:
        return default


def _bool(env: Mapping[str, str], name: str, default: bool = False) -> bool:
    raw = env.get(name)
    if raw is None:
        return default
    return raw.strip().lower() in {"1", "true", "yes", "on"}


def load_config(env: Mapping[str, str] | None = None) -> dict:
    env = environ if env is None else env
    max_upload_mb = _int(env, "MAX_UPLOAD_MB", 10)
    return {
        "SERVICE_NAME": "gateway",
        "LOG_LEVEL": env.get("LOG_LEVEL", "INFO"),
        "DATABASE_URL": env.get("DATABASE_URL", "sqlite:///gateway.db"),
        "INTERNAL_TOKEN": env.get("INTERNAL_TOKEN", "dev-internal-token"),
        "FILE_SERVICE_URL": env.get("FILE_SERVICE_URL", "http://localhost:8001"),
        "ANALYSIS_URL": env.get("ANALYSIS_URL", "http://localhost:8002"),
        "FILE_TIMEOUT_SECONDS": _int(env, "FILE_TIMEOUT_SECONDS", 30),
        "ANALYSIS_TIMEOUT_SECONDS": _int(env, "ANALYSIS_TIMEOUT_SECONDS", 60),
        "HEALTH_TIMEOUT_SECONDS": _int(env, "HEALTH_TIMEOUT_SECONDS", 3),
        "MAX_UPLOAD_MB": max_upload_mb,
        # Multipart adds overhead; the upload route enforces the exact file limit.
        "MAX_CONTENT_LENGTH": (max_upload_mb + 2) * 1024 * 1024,
        "ASSIGNMENT_PAGE_SIZE": _int(env, "ASSIGNMENT_PAGE_SIZE", 20),
        "SECRET_KEY": env.get("SESSION_SECRET", "dev-session-secret"),
        "SESSION_COOKIE_HTTPONLY": True,
        "SESSION_COOKIE_SAMESITE": "Lax",
        "SESSION_COOKIE_SECURE": _bool(env, "SESSION_COOKIE_SECURE", False),
        "PERMANENT_SESSION_LIFETIME": timedelta(hours=8),
        "BOOTSTRAP_ADMIN_LOGIN": env.get("BOOTSTRAP_ADMIN_LOGIN", "admin"),
        "BOOTSTRAP_ADMIN_PASSWORD": env.get("BOOTSTRAP_ADMIN_PASSWORD", "admin"),
        "DEMO_SEED": _bool(env, "DEMO_SEED", False),
    }
