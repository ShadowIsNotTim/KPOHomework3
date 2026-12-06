"""Structured JSON logging with request/correlation context.

The same module is copied into every service image.  Domain code must not
import it; only API/infrastructure layers do.
"""
from __future__ import annotations

import json
import logging
import sys
import time
import uuid
from contextvars import ContextVar
from datetime import datetime, timezone
from typing import Any

request_id_ctx: ContextVar[str | None] = ContextVar("request_id", default=None)
correlation_id_ctx: ContextVar[str | None] = ContextVar("correlation_id", default=None)

_ACCESS_SKIP_PREFIXES = ("/health", "/static")


class JsonFormatter(logging.Formatter):
    def __init__(self, service: str) -> None:
        super().__init__()
        self.service = service

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "ts": datetime.now(timezone.utc)
            .isoformat(timespec="milliseconds")
            .replace("+00:00", "Z"),
            "level": record.levelname.lower(),
            "service": self.service,
            "event": record.getMessage(),
        }
        fields = getattr(record, "fields", None) or {}
        for key, value in fields.items():
            if value is not None:
                payload[key] = value

        for key, ctx in (
            ("request_id", request_id_ctx),
            ("correlation_id", correlation_id_ctx),
        ):
            if key not in payload:
                value = ctx.get()
                if value:
                    payload[key] = value

        if record.exc_info:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


def configure_logging(service: str, level: str = "INFO") -> None:
    handler = logging.StreamHandler(sys.stdout)
    handler.setFormatter(JsonFormatter(service))
    root = logging.getLogger()
    root.handlers.clear()
    root.addHandler(handler)
    root.setLevel(getattr(logging, level.upper(), logging.INFO))
    # Flask's dev server access log is noisy and duplicates our middleware.
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def log_event(event: str, level: int = logging.INFO, **fields: Any) -> None:
    logging.getLogger("app").log(level, event, extra={"fields": fields})


def current_request_id() -> str | None:
    return request_id_ctx.get()


def current_correlation_id() -> str | None:
    return correlation_id_ctx.get()


def init_request_middleware(app, service: str) -> None:
    """Set request ids, return them in headers and emit one access log line."""
    from flask import g, request

    @app.before_request
    def _assign_request_ids() -> None:
        rid = request.headers.get("X-Request-ID") or uuid.uuid4().hex
        cid = request.headers.get("X-Correlation-ID") or rid
        request_id_ctx.set(rid)
        correlation_id_ctx.set(cid)
        g.request_id = rid
        g.correlation_id = cid
        g.request_started = time.perf_counter()

    @app.after_request
    def _finish_request(response):
        rid = getattr(g, "request_id", None) or request_id_ctx.get()
        cid = getattr(g, "correlation_id", None) or correlation_id_ctx.get()
        if rid:
            response.headers["X-Request-ID"] = rid
        if cid:
            response.headers["X-Correlation-ID"] = cid

        if not request.path.startswith(_ACCESS_SKIP_PREFIXES):
            started = getattr(g, "request_started", None)
            duration = round((time.perf_counter() - started) * 1000, 2) if started else None
            log_event(
                "http_request",
                method=request.method,
                path=request.path,
                status=response.status_code,
                duration_ms=duration,
                user_id=getattr(getattr(g, "user", None), "id", None),
            )
        else:
            started = getattr(g, "request_started", None)
            duration = round((time.perf_counter() - started) * 1000, 2) if started else None
            log_event(
                "health_request",
                level=logging.DEBUG,
                method=request.method,
                path=request.path,
                status=response.status_code,
                duration_ms=duration,
            )
        return response
