"""Application errors and the shared JSON error envelope."""
from __future__ import annotations

import logging

from .logging_utils import current_request_id, log_event


class AppError(Exception):
    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        *,
        service: str | None = None,
        retryable: bool = False,
        extra: dict | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.service = service
        self.retryable = retryable
        self.extra = extra or {}


def error_payload(error: AppError, default_service: str) -> dict:
    payload = {
        "code": error.code,
        "message": error.message,
        "service": error.service or default_service,
        "retryable": error.retryable,
        "request_id": current_request_id(),
    }
    for key, value in error.extra.items():
        if value is not None:
            payload[key] = value
    return {"error": payload}


def json_error_response(error: AppError, default_service: str):
    from flask import jsonify

    return jsonify(error_payload(error, default_service)), error.status_code


def handle_app_error(error: AppError, default_service: str):
    level = logging.WARNING if error.status_code < 500 else logging.ERROR
    log_event(
        "request_error",
        level=level,
        status=error.status_code,
        error_code=error.code,
        error_service=error.service or default_service,
        retryable=error.retryable,
    )
    return json_error_response(error, default_service)
