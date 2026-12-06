from __future__ import annotations

from flask import Blueprint, current_app, g, jsonify, render_template
from sqlalchemy import text

bp = Blueprint("health", __name__)


def _collect() -> tuple[dict, int]:
    database = {"status": "up"}
    try:
        g.db.execute(text("SELECT 1"))
    except Exception as error:  # noqa: BLE001 - health must never raise
        g.db.rollback()
        database = {"status": "down", "error": type(error).__name__}

    file_health = current_app.extensions["file_client"].health()
    analysis_health = current_app.extensions["analysis_client"].health()
    checks = {
        "database": database,
        "file_service": file_health,
        "analysis": analysis_health,
    }
    healthy = all(check.get("status") == "up" for check in checks.values())
    if database["status"] == "down":
        status_code = 503
        overall = "down"
    elif not healthy:
        status_code = 200
        overall = "degraded"
    else:
        status_code = 200
        overall = "ok"
    return (
        {"status": overall, "service": "gateway", "checks": checks},
        status_code,
    )


@bp.get("/health/ready")
def ready():
    database = {"status": "up"}
    try:
        g.db.execute(text("SELECT 1"))
    except Exception as error:  # noqa: BLE001
        g.db.rollback()
        database = {"status": "down", "error": type(error).__name__}
        return (
            jsonify(
                {
                    "status": "not_ready",
                    "service": "gateway",
                    "checks": {"database": database},
                }
            ),
            503,
        )
    return jsonify(
        {
            "status": "ready",
            "service": "gateway",
            "checks": {"database": database},
        }
    )


@bp.get("/api/health")
def api_health():
    payload, status_code = _collect()
    return jsonify(payload), status_code


@bp.get("/health")
def health_page():
    payload, status_code = _collect()
    return render_template("health.html", health=payload), status_code
