from __future__ import annotations

from flask import Blueprint, g, jsonify, request

from common.errors import AppError, error_payload
from common.timeutils import isoformat

from ..dependencies import get_gateway_service
from ..security import login_required
from ..services import AnalysisFailed

bp = Blueprint("api", __name__)


def _serialize_summary(summary) -> dict:
    return {
        "assignment_id": str(summary.assignment.id),
        "total": summary.total,
        "passed": summary.passed,
        "failed": summary.failed,
        "degraded": summary.degraded,
        "warnings": summary.warnings,
        "items": [
            {
                "submission_id": str(item.submission.id),
                "user_login": item.submission.author.login,
                "created_at": isoformat(item.submission.created_at),
                "status": item.submission.status,
                "report": item.report,
            }
            for item in summary.items
        ],
    }


def _serialize_card(card) -> dict:
    latest = card.latest_submission
    return {
        "id": str(card.assignment.id),
        "title": card.assignment.title,
        "description": card.assignment.description,
        "language": card.assignment.language,
        "groups": card.group_names,
        "can_submit": card.can_submit,
        "can_view_summary": card.can_view_summary,
        "submission_count": card.submission_count,
        "latest_submission": latest.to_dict() if latest else None,
    }


@bp.get("/api/assignments")
@login_required
def list_assignments():
    cards = get_gateway_service().list_assignments(g.user)
    return jsonify({"assignments": [_serialize_card(card) for card in cards]})


@bp.post("/api/submissions")
@login_required
def create_submission():
    upload = request.files.get("file")
    if upload is None:
        raise AppError(
            "FILE_REQUIRED",
            "Multipart field 'file' is required",
            400,
            service="gateway",
        )
    assignment_id = request.form.get("assignment_id", "")
    try:
        submission, report = get_gateway_service().submit(
            g.user,
            assignment_id,
            upload,
        )
    except AnalysisFailed as failure:
        return (
            jsonify(error_payload(failure.cause, "gateway")),
            failure.cause.status_code,
        )
    return (
        jsonify({"submission": submission.to_dict(), "report": report}),
        201,
    )


@bp.get("/api/submissions/<submission_id>")
@login_required
def get_submission(submission_id: str):
    view = get_gateway_service().get_submission(g.user, submission_id)
    return jsonify(
        {
            "submission": view.submission.to_dict(),
            "artifact": view.artifact,
            "report": view.report,
            "warnings": view.warnings,
        }
    )


@bp.post("/api/submissions/<submission_id>/analysis")
@login_required
def retry_analysis(submission_id: str):
    try:
        view = get_gateway_service().retry_analysis(g.user, submission_id)
    except AnalysisFailed as failure:
        return (
            jsonify(error_payload(failure.cause, "gateway")),
            failure.cause.status_code,
        )
    return jsonify(
        {
            "submission": view.submission.to_dict(),
            "artifact": view.artifact,
            "report": view.report,
            "warnings": view.warnings,
        }
    )


@bp.get("/api/assignments/<assignment_id>/reports")
@login_required
def assignment_reports(assignment_id: str):
    summary = get_gateway_service().get_summary(g.user, assignment_id)
    return jsonify(_serialize_summary(summary))


@bp.get("/assignments/<assignment_id>/reports.json")
@login_required
def assignment_reports_json_alias(assignment_id: str):
    """JSON alias for the exact path shape used in the assignment statement."""
    summary = get_gateway_service().get_summary(g.user, assignment_id)
    return jsonify(_serialize_summary(summary))
