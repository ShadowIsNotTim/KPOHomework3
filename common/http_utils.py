"""Small Flask/HTTP helpers shared by services."""
from __future__ import annotations

import logging
import secrets

from flask import g, request

from .errors import AppError, json_error_response
from .logging_utils import log_event


def wants_json() -> bool:
    return request.path.startswith("/api/") or request.path.endswith(".json")


def request_id() -> str | None:
    return getattr(g, "request_id", None)


def install_db_session(app, session_factory) -> None:
    @app.before_request
    def _open_db_session() -> None:
        g.db = session_factory()

    @app.teardown_request
    def _close_db_session(exc=None) -> None:
        session = g.pop("db", None)
        if session is not None:
            session.close()


def install_internal_token(app, token: str, service: str) -> None:
    """Protect /internal/* endpoints with a constant-time token comparison."""

    @app.before_request
    def _check_internal_token():
        if not request.path.startswith("/internal/"):
            return None
        supplied = request.headers.get("X-Internal-Token", "")
        if not supplied or not secrets.compare_digest(supplied, token):
            raise AppError(
                "INTERNAL_UNAUTHORIZED",
                "Invalid or missing internal service token",
                401,
                service=service,
            )
        return None


def register_json_error_handlers(app, service: str) -> None:
    """For File/Analysis: every error is JSON."""

    from flask import jsonify
    from sqlalchemy.exc import SQLAlchemyError
    from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

    @app.errorhandler(AppError)
    def _app_error(error: AppError):
        level = logging.WARNING if error.status_code < 500 else logging.ERROR
        log_event(
            "request_error",
            level=level,
            status=error.status_code,
            error_code=error.code,
            error_service=error.service or service,
        )
        return json_error_response(error, service)

    @app.errorhandler(SQLAlchemyError)
    def _database_error(error: SQLAlchemyError):
        log_event(
            "database_error",
            level=logging.ERROR,
            error_type=type(error).__name__,
        )
        return json_error_response(
            AppError(
                "DATABASE_UNAVAILABLE",
                "Database is unavailable",
                503,
                service=service,
                retryable=True,
            ),
            service,
        )

    @app.errorhandler(RequestEntityTooLarge)
    def _too_large(_error):
        error = AppError(
            "FILE_TOO_LARGE",
            "Uploaded file exceeds the configured limit",
            413,
            service=service,
        )
        return json_error_response(error, service)

    @app.errorhandler(HTTPException)
    def _http_error(error: HTTPException):
        app_error = AppError(
            error.name.upper().replace(" ", "_"),
            error.description,
            error.code or 500,
            service=service,
            retryable=(error.code or 500) >= 500,
        )
        return json_error_response(app_error, service)

    @app.errorhandler(Exception)
    def _unexpected(error: Exception):
        log_event(
            "unhandled_exception",
            level=logging.ERROR,
            error_code="INTERNAL_ERROR",
            error_type=type(error).__name__,
        )
        logging.getLogger("app").error("unhandled_exception", exc_info=error)
        return (
            jsonify(
                {
                    "error": {
                        "code": "INTERNAL_ERROR",
                        "message": "Internal server error",
                        "service": service,
                        "retryable": False,
                        "request_id": request_id(),
                    }
                }
            ),
            500,
        )
