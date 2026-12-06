"""Internal Analysis API."""
from __future__ import annotations

import uuid

from flask import Blueprint, current_app, g, jsonify, request
from sqlalchemy import text

from common.errors import AppError

from .application.analyze import AnalyzeSubmission
from .repository import ReportRepository

bp = Blueprint("internal", __name__)
health_bp = Blueprint("health", __name__)

SUPPORTED_LANGUAGES = {"rust", "go", "python", "cpp", "any"}


def _uuid_field(value, field: str) -> str:
    if not isinstance(value, str) or not value:
        raise AppError(
            "VALIDATION_ERROR",
            f"'{field}' must be a UUID string",
            400,
            service="analysis",
        )
    try:
        return str(uuid.UUID(value))
    except ValueError as error:
        raise AppError(
            "VALIDATION_ERROR",
            f"'{field}' must be a UUID string",
            400,
            service="analysis",
        ) from error


@bp.post("/internal/analyses")
def analyze_submission():
    body = request.get_json(silent=True)
    if not isinstance(body, dict):
        raise AppError(
            "VALIDATION_ERROR",
            "Request body must be a JSON object",
            400,
            service="analysis",
        )

    submission_id = _uuid_field(body.get("submission_id"), "submission_id")
    assignment_id = _uuid_field(body.get("assignment_id"), "assignment_id")
    artifact_url = body.get("artifact_url")
    if not isinstance(artifact_url, str) or not artifact_url.startswith(
        ("http://", "https://")
    ):
        raise AppError(
            "VALIDATION_ERROR",
            "'artifact_url' must be an http(s) URL",
            400,
            service="analysis",
        )
    profile = body.get("profile") or {}
    if not isinstance(profile, dict):
        raise AppError(
            "VALIDATION_ERROR",
            "'profile' must be a JSON object",
            400,
            service="analysis",
        )
    language = profile.get("language", "any")
    if language not in SUPPORTED_LANGUAGES:
        raise AppError(
            "VALIDATION_ERROR",
            "'profile.language' must be one of rust, go, python, cpp, any",
            400,
            service="analysis",
        )
    force = bool(body.get("force", False))

    analyzer = AnalyzeSubmission(
        downloader=current_app.extensions["downloader"],
        session_factory=current_app.extensions["session_factory"],
        max_upload_bytes=int(current_app.config["MAX_UPLOAD_MB"]) * 1024 * 1024,
        max_uncompressed_bytes=int(current_app.config["MAX_UNCOMPRESSED_MB"])
        * 1024
        * 1024,
        max_files=int(current_app.config["MAX_ARCHIVE_FILES"]),
        max_compression_ratio=int(current_app.config["MAX_COMPRESSION_RATIO"]),
    )
    report = analyzer.execute(
        submission_id=submission_id,
        assignment_id=assignment_id,
        artifact_url=artifact_url,
        profile=profile,
        force=force,
    )
    return jsonify({"report": report})


@bp.get("/internal/reports/<submission_id>")
def get_report(submission_id: str):
    submission_id = _uuid_field(submission_id, "submission_id")
    row = ReportRepository(g.db).get(submission_id)
    if row is None:
        raise AppError(
            "REPORT_NOT_FOUND",
            "Report not found",
            404,
            service="analysis",
        )
    return jsonify({"report": row.to_dict()})


@bp.get("/internal/reports")
def list_reports():
    assignment_id = _uuid_field(request.args.get("assignment_id"), "assignment_id")
    rows = ReportRepository(g.db).list_by_assignment(assignment_id)
    return jsonify({"reports": [row.to_dict() for row in rows]})


@health_bp.get("/health")
def health():
    return jsonify({"status": "ok", "service": "analysis"})


@health_bp.get("/health/ready")
def health_ready():
    try:
        g.db.execute(text("SELECT 1"))
        return jsonify(
            {
                "status": "ready",
                "service": "analysis",
                "checks": {"database": {"status": "up"}},
            }
        )
    except Exception as error:  # noqa: BLE001 - readiness must never raise
        g.db.rollback()
        return (
            jsonify(
                {
                    "status": "not_ready",
                    "service": "analysis",
                    "checks": {
                        "database": {"status": "down", "error": type(error).__name__}
                    },
                }
            ),
            503,
        )
