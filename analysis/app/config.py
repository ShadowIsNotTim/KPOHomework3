"""Analysis service configuration, loaded from env at app creation."""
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
    return {
        "SERVICE_NAME": "analysis",
        "LOG_LEVEL": env.get("LOG_LEVEL", "INFO"),
        "DATABASE_URL": env.get("DATABASE_URL", "sqlite:///analysis.db"),
        "INTERNAL_TOKEN": env.get("INTERNAL_TOKEN", "dev-internal-token"),
        "MAX_UPLOAD_MB": _int(env, "MAX_UPLOAD_MB", 10),
        "DOWNLOAD_CONNECT_TIMEOUT": _int(env, "DOWNLOAD_CONNECT_TIMEOUT", 5),
        "DOWNLOAD_READ_TIMEOUT": _int(env, "DOWNLOAD_READ_TIMEOUT", 30),
        "MAX_UNCOMPRESSED_MB": _int(env, "MAX_UNCOMPRESSED_MB", 100),
        "MAX_ARCHIVE_FILES": _int(env, "MAX_ARCHIVE_FILES", 1000),
        "MAX_COMPRESSION_RATIO": _int(env, "MAX_COMPRESSION_RATIO", 100),
    }
