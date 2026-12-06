"""File service configuration.

Environment variables are read when the application is created, not when the
module is imported. This keeps the values passed to the container explicit and
allows tests to build an application with a custom environment.
"""
from __future__ import annotations

from os import environ
from typing import Mapping


def _int(env: Mapping[str, str], name: str, default: int) -> int:
    try:
        return int(env.get(name, str(default)))
    except ValueError:
        return default


def load_config(env: Mapping[str, str] | None = None) -> dict:
    env = environ if env is None else env
    max_upload_mb = _int(env, "MAX_UPLOAD_MB", 10)
    return {
        "SERVICE_NAME": "file-service",
        "LOG_LEVEL": env.get("LOG_LEVEL", "INFO"),
        "DATABASE_URL": env.get("DATABASE_URL", "sqlite:///file.db"),
        "INTERNAL_TOKEN": env.get("INTERNAL_TOKEN", "dev-internal-token"),
        "MAX_UPLOAD_MB": max_upload_mb,
        # Multipart adds overhead; the upload route enforces the exact file limit.
        "MAX_CONTENT_LENGTH": (max_upload_mb + 2) * 1024 * 1024,
        "PRESIGN_TTL_SECONDS": _int(env, "PRESIGN_TTL_SECONDS", 900),
        "S3_ENDPOINT": env.get("S3_ENDPOINT", "http://localhost:9000"),
        "S3_BUCKET": env.get("S3_BUCKET", "vyshbuild"),
        "S3_ACCESS_KEY": env.get("S3_ACCESS_KEY", "rustfsadmin"),
        "S3_SECRET_KEY": env.get("S3_SECRET_KEY", "rustfsadmin"),
        "S3_REGION": env.get("S3_REGION", "us-east-1"),
    }
