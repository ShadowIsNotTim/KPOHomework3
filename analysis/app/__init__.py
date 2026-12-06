"""Analysis service application factory."""
from __future__ import annotations

from flask import Flask

from common.db import init_schema, make_engine, make_session_factory
from common.http_utils import install_db_session, install_internal_token, register_json_error_handlers
from common.logging_utils import configure_logging, init_request_middleware, log_event

from .api import bp as internal_bp
from .api import health_bp
from .config import load_config
from .infrastructure.downloader import ArtifactDownloader
from .models import Base


def create_app(config_overrides: dict | None = None, downloader=None) -> Flask:
    app = Flask(__name__)
    app.config.update(load_config())
    if config_overrides:
        app.config.update(config_overrides)

    configure_logging(app.config["SERVICE_NAME"], app.config["LOG_LEVEL"])

    engine = make_engine(app.config["DATABASE_URL"])
    session_factory = make_session_factory(engine)
    init_schema(engine, Base.metadata)

    max_bytes = int(app.config["MAX_UPLOAD_MB"]) * 1024 * 1024
    app.extensions["engine"] = engine
    app.extensions["session_factory"] = session_factory
    app.extensions["downloader"] = downloader or ArtifactDownloader(
        max_bytes=max_bytes,
        connect_timeout=int(app.config["DOWNLOAD_CONNECT_TIMEOUT"]),
        read_timeout=int(app.config["DOWNLOAD_READ_TIMEOUT"]),
    )

    init_request_middleware(app, app.config["SERVICE_NAME"])
    install_db_session(app, session_factory)
    install_internal_token(app, app.config["INTERNAL_TOKEN"], app.config["SERVICE_NAME"])
    register_json_error_handlers(app, app.config["SERVICE_NAME"])

    app.register_blueprint(internal_bp)
    app.register_blueprint(health_bp)

    @app.cli.command("db-init")
    def db_init() -> None:
        """Create tables (idempotent)."""
        init_schema(engine, Base.metadata)
        log_event("database_schema_ready")

    return app
