from __future__ import annotations

from flask import (
    Blueprint,
    Response,
    current_app,
    flash,
    g,
    redirect,
    render_template,
    request,
    stream_with_context,
    url_for,
)

from common.errors import AppError

from ..dependencies import get_gateway_service
from ..security import login_required
from ..services import AnalysisFailed

bp = Blueprint("pages", __name__)


@bp.get("/")
def index():
    if g.user is None:
        return redirect(url_for("auth.login"))
    return redirect(url_for("pages.assignments"))


@bp.get("/assignments")
@login_required
def assignments():
    cards = get_gateway_service().list_assignments(g.user)
    return render_template("assignments.html", cards=cards)


@bp.get("/assignments/<assignment_id>")
@login_required
def assignment_detail(assignment_id: str):
    detail = get_gateway_service().get_assignment(g.user, assignment_id)
    all_total = detail.all_total
    student_filter = request.args.get("student", "").strip()
    status_filter = request.args.get("status", "all")
    if status_filter not in {"all", "passed", "failed", "missing"}:
        status_filter = "all"

    def matches_status(item) -> bool:
        if status_filter == "passed":
            return bool(item.report and item.report.get("success"))
        if status_filter == "failed":
            return bool(item.report and item.report.get("success") is False)
        if status_filter == "missing":
            return item.report is None
        return True

    query = student_filter.lower()
    filtered = [
        item
        for item in detail.results
        if (not query or query in item.submission.author.login.lower())
        and matches_status(item)
    ]

    per_page = max(1, int(current_app.config.get("ASSIGNMENT_PAGE_SIZE", 20)))
    try:
        page = int(request.args.get("page", "1"))
    except ValueError:
        page = 1
    page = max(1, page)
    filtered_total = len(filtered)
    pages = max(1, (filtered_total + per_page - 1) // per_page)
    page = min(page, pages)
    start = (page - 1) * per_page

    detail.results = filtered[start : start + per_page]
    detail.all_total = all_total
    detail.filtered_total = filtered_total
    detail.page = page
    detail.per_page = per_page
    detail.pages = pages
    detail.student_filter = student_filter
    detail.status_filter = status_filter
    return render_template("assignment_detail.html", detail=detail)


@bp.post("/submissions")
@login_required
def create_submission():
    assignment_id = request.form.get("assignment_id", "")
    upload = request.files.get("file")
    if upload is None:
        flash("Выберите ZIP-файл для загрузки.", "error")
        return redirect(
            url_for("pages.assignment_detail", assignment_id=assignment_id)
        )
    try:
        submission, report = get_gateway_service().submit(
            g.user, assignment_id, upload
        )
    except AnalysisFailed as failure:
        flash(
            "Сдача сохранена, но анализ не выполнен: "
            f"{failure.cause.message}. ID сдачи: {failure.submission.id}",
            "warning",
        )
        return redirect(
            url_for(
                "pages.submission_detail", submission_id=str(failure.submission.id)
            )
        )
    except AppError as error:
        flash(error.message, "error")
        if error.status_code in {400, 403, 404, 413}:
            return redirect(
                url_for("pages.assignment_detail", assignment_id=assignment_id)
            )
        raise

    flash(
        f"Сдача сохранена. Результат: {report.get('status', 'unknown')}.",
        "success" if report.get("success") else "warning",
    )
    return redirect(
        url_for("pages.submission_detail", submission_id=str(submission.id))
    )


@bp.get("/submissions/<submission_id>")
@login_required
def submission_detail(submission_id: str):
    view = get_gateway_service().get_submission(g.user, submission_id)
    return render_template("submission_detail.html", view=view)


@bp.post("/submissions/<submission_id>/analysis")
@login_required
def retry_analysis(submission_id: str):
    try:
        view = get_gateway_service().retry_analysis(g.user, submission_id)
    except AnalysisFailed as failure:
        flash(
            f"Повторная проверка не удалась: {failure.cause.message}",
            "warning",
        )
        return redirect(
            url_for("pages.submission_detail", submission_id=submission_id)
        )
    flash(
        f"Проверка завершена: {view.report.get('status') if view.report else '—'}.",
        "success",
    )
    return redirect(
        url_for("pages.submission_detail", submission_id=submission_id)
    )


@bp.get("/submissions/<submission_id>/artifact")
@login_required
def download_artifact(submission_id: str):
    upstream = get_gateway_service().download_artifact(g.user, submission_id)

    def generate():
        try:
            for chunk in upstream.iter_content(64 * 1024):
                if chunk:
                    yield chunk
        finally:
            upstream.close()

    response = Response(
        stream_with_context(generate()),
        mimetype=upstream.headers.get("Content-Type", "application/zip"),
    )
    for header in ("Content-Disposition", "Content-Length"):
        if upstream.headers.get(header):
            response.headers[header] = upstream.headers[header]
    return response


@bp.get("/assignments/<assignment_id>/reports")
@login_required
def assignment_reports(assignment_id: str):
    summary = get_gateway_service().get_summary(g.user, assignment_id)
    return render_template("summary.html", summary=summary)
