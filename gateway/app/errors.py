"""HTML/JSON error rendering for the Gateway."""
from __future__ import annotations

import logging

from flask import jsonify, render_template
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.exceptions import HTTPException, RequestEntityTooLarge

from common.errors import AppError, json_error_response
from common.http_utils import request_id, wants_json
from common.logging_utils import log_event

STATUS_MESSAGES = {
    400: "Некорректный запрос",
    401: "Требуется авторизация",
    403: "Доступ запрещён",
    404: "Страница не найдена",
    405: "Метод не разрешён",
    413: "Файл слишком большой",
    500: "Внутренняя ошибка сервера",
}
STATUS_CODES = {
    400: "BAD_REQUEST",
    401: "AUTH_REQUIRED",
    403: "ACCESS_DENIED",
    404: "NOT_FOUND",
    405: "METHOD_NOT_ALLOWED",
    413: "FILE_TOO_LARGE",
    500: "INTERNAL_ERROR",
}


def _render_html(error: AppError):
    return (
        render_template("error.html", error=error, request_id=request_id()),
        error.status_code,
    )


def _handle(error: AppError):
    level = logging.WARNING if error.status_code < 500 else logging.ERROR
    if error.code in {"ACCESS_DENIED", "AUTH_REQUIRED", "CSRF_INVALID"}:
        log_event(
            "access_denied",
            level=logging.WARNING,
            status=error.status_code,
            error_code=error.code,
        )
    log_event(
        "request_error",
        level=level,
        status=error.status_code,
        error_code=error.code,
        error_service=error.service or "gateway",
        retryable=error.retryable,
    )
    if wants_json():
        return json_error_response(error, "gateway")
    return _render_html(error)


def install_error_handlers(app) -> None:
    @app.errorhandler(AppError)
    def _app_error(error: AppError):
        return _handle(error)

    @app.errorhandler(RequestEntityTooLarge)
    def _too_large(_error):
        return _handle(
            AppError(
                "FILE_TOO_LARGE",
                "Файл превышает допустимый размер",
                413,
                service="gateway",
            )
        )

    @app.errorhandler(SQLAlchemyError)
    def _database_error(error: SQLAlchemyError):
        log_event(
            "database_error",
            level=logging.ERROR,
            error_type=type(error).__name__,
        )
        return _handle(
            AppError(
                "DATABASE_UNAVAILABLE",
                "База данных недоступна",
                503,
                service="gateway",
                retryable=True,
            )
        )

    @app.errorhandler(HTTPException)
    def _http_error(error: HTTPException):
        status = error.code or 500
        return _handle(
            AppError(
                STATUS_CODES.get(status, error.name.upper().replace(" ", "_")),
                STATUS_MESSAGES.get(status, error.description),
                status,
                service="gateway",
                retryable=status >= 500,
            )
        )

    @app.errorhandler(Exception)
    def _unexpected(error: Exception):
        logging.getLogger("app").error("unhandled_exception", exc_info=error)
        log_event(
            "unhandled_exception",
            level=logging.ERROR,
            error_type=type(error).__name__,
        )
        if wants_json():
            return (
                jsonify(
                    {
                        "error": {
                            "code": "INTERNAL_ERROR",
                            "message": "Внутренняя ошибка сервера",
                            "service": "gateway",
                            "retryable": False,
                            "request_id": request_id(),
                        }
                    }
                ),
                500,
            )
        return (
            render_template(
                "error.html",
                error=AppError(
                    "INTERNAL_ERROR",
                    "Внутренняя ошибка сервера",
                    500,
                    service="gateway",
                ),
                request_id=request_id(),
            ),
            500,
        )
