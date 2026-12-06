"""Gateway application factory (composition root + Flask wiring)."""
from __future__ import annotations

from datetime import datetime, timezone

from flask import Flask, g

from common.db import init_schema, make_engine, make_session_factory
from common.http_utils import install_db_session
from common.logging_utils import configure_logging, init_request_middleware

from .blueprints.admin import bp as admin_bp
from .blueprints.api import bp as api_bp
from .blueprints.auth import bp as auth_bp
from .blueprints.health import bp as health_bp
from .blueprints.pages import bp as pages_bp
from .cli import register_cli
from .clients import AnalysisClient, FileClient
from .config import load_config
from .domain import Role
from .errors import install_error_handlers
from .models import Base
from .security import get_csrf_token, install_security

CHECK_TITLES = {
    "file_present": "Файл присутствует",
    "size_limit": "Размер в пределах лимита",
    "zip_valid": "Корректный ZIP",
    "safe_archive": "Безопасный архив",
    "source_files": "Исходники проекта",
    "build_marker": "Маркер сборки",
    "run_marker": "Маркер запуска",
    "readme_present": "README",
    "no_binaries": "Без бинарников",
    "compose_valid": "Валидный compose",
}
SUBMISSION_STATUSES = {
    "pending": "Ожидает анализа",
    "analyzed": "Проверено",
    "analysis_failed": "Ошибка анализа",
}


def _format_dt(value) -> str:
    if value is None:
        return "—"
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.strftime("%d.%m.%Y %H:%M")


def _format_iso_dt(value) -> str:
    if not value:
        return "—"
    try:
        parsed = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return str(value)
    return _format_dt(parsed)


def _role_label(value) -> str:
    return Role.from_value(value).label


def _status_label(value: str | None) -> str:
    if value in {"passed", "failed"}:
        return {"passed": "Пройдено", "failed": "Провалено"}.get(value, value)
    return SUBMISSION_STATUSES.get(value or "", value or "—")


def _check_title(name: str) -> str:
    return CHECK_TITLES.get(name, name)


def _language_label(value: str | None) -> str:
    return {
        "rust": "Rust",
        "go": "Go",
        "python": "Python 3",
        "cpp": "C++",
        "any": "Any",
    }.get((value or "").lower(), value or "—")


def create_app(
    config_overrides: dict | None = None,
    file_client=None,
    analysis_client=None,
) -> Flask:
    app = Flask(__name__)
    app.config.update(load_config())
    if config_overrides:
        app.config.update(config_overrides)

    configure_logging(app.config["SERVICE_NAME"], app.config["LOG_LEVEL"])

    engine = make_engine(app.config["DATABASE_URL"])
    session_factory = make_session_factory(engine)
    init_schema(engine, Base.metadata)

    app.extensions["engine"] = engine
    app.extensions["session_factory"] = session_factory
    app.extensions["file_client"] = file_client or FileClient(
        base_url=app.config["FILE_SERVICE_URL"],
        token=app.config["INTERNAL_TOKEN"],
        timeout=int(app.config["FILE_TIMEOUT_SECONDS"]),
        health_timeout=int(app.config["HEALTH_TIMEOUT_SECONDS"]),
    )
    app.extensions["analysis_client"] = analysis_client or AnalysisClient(
        base_url=app.config["ANALYSIS_URL"],
        token=app.config["INTERNAL_TOKEN"],
        timeout=int(app.config["ANALYSIS_TIMEOUT_SECONDS"]),
        health_timeout=int(app.config["HEALTH_TIMEOUT_SECONDS"]),
    )

    init_request_middleware(app, app.config["SERVICE_NAME"])
    install_db_session(app, session_factory)
    install_security(app)

    app.register_blueprint(auth_bp)
    app.register_blueprint(pages_bp)
    app.register_blueprint(api_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(health_bp)
    install_error_handlers(app)

    app.jinja_env.globals["csrf_token"] = get_csrf_token
    app.jinja_env.globals["Role"] = Role
    app.jinja_env.globals["check_title"] = _check_title
    app.jinja_env.globals["status_label"] = _status_label
    app.jinja_env.filters["dt"] = _format_dt
    app.jinja_env.filters["iso_dt"] = _format_iso_dt
    app.jinja_env.filters["role_label"] = _role_label
    app.jinja_env.filters["language_label"] = _language_label

    @app.context_processor
    def _inject_context():
        return {
            "current_user": getattr(g, "user", None),
            "request_id": getattr(g, "request_id", None),
        }

    register_cli(app)
    return app
