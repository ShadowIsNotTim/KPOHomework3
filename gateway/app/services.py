"""Gateway application layer: use cases and orchestration (BFF/Facade)."""
from __future__ import annotations

import io
import logging
import re
import uuid
import zipfile
from dataclasses import dataclass
from typing import Any

from sqlalchemy.exc import SQLAlchemyError
from werkzeug.security import check_password_hash, generate_password_hash

from common.errors import AppError
from common.logging_utils import log_event

from .clients import AnalysisClient, FileClient, UpstreamError
from .domain import (
    Role,
    can_manage_assignments,
    can_manage_users,
    can_submit,
    can_view_assignment,
    can_view_submission,
    can_view_summary,
)
from .models import Assignment, Group, Submission, User
from .repository import (
    AssignmentRepository,
    GroupRepository,
    SubmissionRepository,
    UserRepository,
)

LOGIN_RE = re.compile(r"^[a-z0-9_.-]{3,64}$")
LANGUAGES = {"rust", "go", "python", "cpp", "any"}


def _report_for_submission(
    submission: Submission, reports_by_submission: dict[str, dict]
) -> dict | None:
    """A report is current only when the last attempt finished successfully."""
    if submission.status != "analyzed":
        return None
    return reports_by_submission.get(str(submission.id))


class AnalysisFailed(Exception):
    def __init__(self, submission: Submission, cause: AppError) -> None:
        cause.extra.setdefault("submission_id", str(submission.id))
        super().__init__(cause.message)
        self.submission = submission
        self.cause = cause


@dataclass
class AssignmentCard:
    assignment: Assignment
    group_names: list[str]
    latest_submission: Submission | None
    submission_count: int
    can_view_summary: bool
    can_submit: bool


@dataclass
class AssignmentResult:
    submission: Submission
    report: dict | None
    is_top: bool


@dataclass
class AssignmentDetail:
    assignment: Assignment
    group_names: list[str]
    results: list[AssignmentResult]
    warnings: list[str]
    can_view_summary: bool
    can_submit: bool
    all_total: int = 0
    filtered_total: int = 0
    page: int = 1
    per_page: int = 20
    pages: int = 1
    student_filter: str = ""
    status_filter: str = "all"


@dataclass
class SubmissionView:
    submission: Submission
    artifact: dict | None
    report: dict | None
    warnings: list[str]
    can_retry: bool


@dataclass
class SummaryItem:
    submission: Submission
    report: dict | None


@dataclass
class SummaryView:
    assignment: Assignment
    items: list[SummaryItem]
    total: int
    passed: int
    failed: int
    degraded: bool
    warnings: list[str]


class GatewayService:
    def __init__(
        self,
        session,
        file_client: FileClient,
        analysis_client: AnalysisClient,
        max_upload_mb: int,
    ) -> None:
        self.session = session
        self.file_client = file_client
        self.analysis_client = analysis_client
        self.max_upload_bytes = max_upload_mb * 1024 * 1024
        self.users = UserRepository(session)
        self.groups = GroupRepository(session)
        self.assignments = AssignmentRepository(session)
        self.submissions = SubmissionRepository(session)

    # ---------- auth ----------

    def authenticate(self, login: str, password: str) -> User:
        if not login or not password:
            raise AppError(
                "VALIDATION_ERROR",
                "Login and password are required",
                400,
                service="gateway",
            )
        user = self.users.get_by_login(login)
        if (
            user is None
            or not user.is_active
            or not check_password_hash(user.password_hash, password)
        ):
            log_event("login_failed", level=logging.WARNING)
            raise AppError(
                "INVALID_CREDENTIALS",
                "Неверный логин или пароль",
                401,
                service="gateway",
            )
        log_event("login_succeeded", user_id=str(user.id))
        return user

    # ---------- assignments ----------

    def _get_assignment(self, assignment_id: str, status_code: int = 404) -> Assignment:
        assignment = self.assignments.get(
            self._parse_uuid(
                assignment_id,
                "ASSIGNMENT_NOT_FOUND",
                "Assignment not found",
                status_code,
            )
        )
        if assignment is None:
            raise AppError(
                "ASSIGNMENT_NOT_FOUND",
                "Assignment not found",
                404,
                service="gateway",
            )
        return assignment

    def _get_submission(self, submission_id: str) -> Submission:
        submission = self.submissions.get(
            self._parse_uuid(
                submission_id,
                "SUBMISSION_NOT_FOUND",
                "Submission not found",
                404,
            )
        )
        if submission is None:
            raise AppError(
                "SUBMISSION_NOT_FOUND",
                "Submission not found",
                404,
                service="gateway",
            )
        return submission

    @staticmethod
    def _parse_uuid(
        value: Any, code: str, message: str, status_code: int = 404
    ) -> uuid.UUID:
        try:
            return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))
        except (ValueError, TypeError, AttributeError) as error:
            raise AppError(code, message, status_code, service="gateway") from error

    def list_assignments(self, user: User) -> list[AssignmentCard]:
        cards: list[AssignmentCard] = []
        for assignment in self.assignments.list_visible_for(user):
            if user.role_enum == Role.STUDENT:
                count = self.submissions.count_by_user_assignment(
                    user.id, assignment.id
                )
            else:
                count = self.submissions.count_by_assignment(assignment.id)
            cards.append(
                AssignmentCard(
                    assignment=assignment,
                    group_names=sorted(group.name for group in assignment.groups),
                    latest_submission=self.submissions.latest_for_user_assignment(
                        user.id, assignment.id
                    ),
                    submission_count=count,
                    can_view_summary=can_view_summary(user, assignment),
                    can_submit=can_submit(user, assignment),
                )
            )
        return cards

    def _load_assignment_reports(
        self, assignment_id: uuid.UUID
    ) -> tuple[dict[str, dict], list[str], bool]:
        reports_by_submission: dict[str, dict] = {}
        warnings: list[str] = []
        degraded = False
        try:
            for report in self.analysis_client.list_reports(str(assignment_id)):
                submission_key = report.get("submission_id")
                if submission_key:
                    reports_by_submission[str(submission_key)] = report
        except UpstreamError as error:
            degraded = True
            warnings.append(
                "Сервис анализа недоступен: результаты проверки временно недоступны."
            )
            log_event(
                "assignment_reports_degraded",
                level=logging.WARNING,
                assignment_id=str(assignment_id),
                error_code=error.code,
            )
        return reports_by_submission, warnings, degraded

    @staticmethod
    def _top_submission_ids(
        submissions: list[Submission], reports_by_submission: dict[str, dict]
    ) -> set[uuid.UUID]:
        """Latest successful attempt per student, otherwise their latest attempt."""
        by_student: dict[uuid.UUID, list[Submission]] = {}
        for submission in submissions:
            by_student.setdefault(submission.user_id, []).append(submission)

        top_ids: set[uuid.UUID] = set()
        for student_submissions in by_student.values():
            passed = [
                submission
                for submission in student_submissions
                if submission.status == "analyzed"
                and (
                    reports_by_submission.get(str(submission.id)) or {}
                ).get("success")
                is True
            ]
            selected = max(
                passed or student_submissions, key=lambda item: item.created_at
            )
            top_ids.add(selected.id)
        return top_ids

    def get_assignment(self, user: User, assignment_id: str) -> AssignmentDetail:
        assignment = self._get_assignment(assignment_id)
        if not can_view_assignment(user, assignment):
            raise AppError(
                "ACCESS_DENIED",
                "Недостаточно прав для просмотра задания",
                403,
                service="gateway",
            )
        submissions = [
            submission
            for submission in self.submissions.list_by_assignment(assignment.id)
            if can_view_submission(user, submission)
        ]
        reports_by_submission, warnings, _ = self._load_assignment_reports(
            assignment.id
        )
        top_ids = self._top_submission_ids(submissions, reports_by_submission)

        results = [
            AssignmentResult(
                submission=submission,
                report=_report_for_submission(submission, reports_by_submission),
                is_top=submission.id in top_ids,
            )
            for submission in submissions
        ]
        results.sort(key=lambda item: item.submission.created_at, reverse=True)
        results.sort(key=lambda item: item.submission.author.login)

        return AssignmentDetail(
            assignment=assignment,
            group_names=sorted(group.name for group in assignment.groups),
            results=results,
            warnings=warnings,
            can_view_summary=can_view_summary(user, assignment),
            can_submit=can_submit(user, assignment),
            all_total=len(results),
        )

    # ---------- submissions ----------

    def submit(
        self, user: User, assignment_id: str, upload
    ) -> tuple[Submission, dict]:
        assignment = self._get_assignment(assignment_id, status_code=400)
        if not can_submit(user, assignment):
            raise AppError(
                "ACCESS_DENIED",
                "Недостаточно прав для сдачи этого задания",
                403,
                service="gateway",
            )

        filename = (upload.filename or "submission.zip").replace("\\", "/").split("/")[-1]
        filename = filename.replace("\x00", "").strip() or "submission.zip"
        data = upload.read(self.max_upload_bytes + 1)
        if len(data) > self.max_upload_bytes:
            raise AppError(
                "FILE_TOO_LARGE",
                f"Файл превышает лимит {self.max_upload_bytes // (1024 * 1024)} MB",
                413,
                service="gateway",
            )
        if not data or not zipfile.is_zipfile(io.BytesIO(data)):
            raise AppError(
                "INVALID_ARCHIVE",
                "Нужно загрузить корректный ZIP-архив",
                400,
                service="gateway",
            )

        try:
            artifact = self.file_client.upload(filename, data, "application/zip")
        except UpstreamError as error:
            log_event(
                "file_upload_failed",
                level=logging.ERROR,
                error_code=error.code,
                error_service=error.service,
            )
            raise AppError(
                "FILE_STORAGE_UNAVAILABLE",
                "Не удалось сохранить файл: сервис хранения недоступен",
                503,
                service="file-service",
                retryable=True,
            ) from error

        artifact_id = self._parse_uuid(
            artifact.get("artifact_id"),
            "FILE_SERVICE_BAD_RESPONSE",
            "File service returned an invalid artifact id",
            502,
        )
        submission = Submission(
            assignment_id=assignment.id,
            user_id=user.id,
            artifact_id=artifact_id,
            status="pending",
        )
        try:
            self.submissions.add(submission)
        except SQLAlchemyError as error:
            self.session.rollback()
            self._compensate_delete_artifact(artifact_id)
            log_event(
                "submission_save_failed",
                level=logging.ERROR,
                error_type=type(error).__name__,
            )
            raise AppError(
                "DATABASE_UNAVAILABLE",
                "Не удалось сохранить сдачу",
                503,
                service="gateway",
                retryable=True,
            ) from error

        log_event(
            "submission_created",
            submission_id=str(submission.id),
            assignment_id=str(assignment.id),
            user_id=str(user.id),
            artifact_id=str(artifact_id),
            size_bytes=len(data),
        )

        report = self._analyze(submission, assignment, force=False)
        return submission, report

    def _compensate_delete_artifact(self, artifact_id: uuid.UUID) -> None:
        try:
            self.file_client.delete(str(artifact_id))
            log_event("artifact_compensated", artifact_id=str(artifact_id))
        except Exception:  # noqa: BLE001 - compensation is best effort
            log_event(
                "artifact_compensation_failed",
                level=logging.WARNING,
                artifact_id=str(artifact_id),
            )

    def _get_artifact_url(self, submission: Submission) -> str:
        try:
            payload = self.file_client.get_url(str(submission.artifact_id))
        except UpstreamError as error:
            raise AnalysisFailed(
                submission,
                AppError(
                    "FILE_STORAGE_UNAVAILABLE",
                    "Не удалось получить ссылку на артефакт",
                    503,
                    service="file-service",
                    retryable=True,
                ),
            ) from error
        if not isinstance(payload, dict):
            payload = {}
        url = payload.get("url")
        if not url:
            raise AnalysisFailed(
                submission,
                AppError(
                    "FILE_SERVICE_BAD_RESPONSE",
                    "Сервис хранения вернул пустую ссылку на артефакт",
                    502,
                    service="file-service",
                    retryable=True,
                ),
            )
        return url

    def _analyze_once(
        self, submission: Submission, assignment: Assignment, force: bool
    ) -> dict:
        url = self._get_artifact_url(submission)
        try:
            return self.analysis_client.analyze(
                submission_id=str(submission.id),
                assignment_id=str(assignment.id),
                artifact_url=url,
                language=assignment.language,
                force=force,
            )
        except UpstreamError as error:
            if error.code != "ARTIFACT_URL_EXPIRED":
                raise AnalysisFailed(submission, error) from error
            log_event(
                "analysis_url_retry",
                level=logging.WARNING,
                submission_id=str(submission.id),
            )
            refreshed_url = self._get_artifact_url(submission)
            try:
                return self.analysis_client.analyze(
                    submission_id=str(submission.id),
                    assignment_id=str(assignment.id),
                    artifact_url=refreshed_url,
                    language=assignment.language,
                    force=force,
                )
            except UpstreamError as retry_error:
                raise AnalysisFailed(submission, retry_error) from retry_error

    def _analyze(
        self, submission: Submission, assignment: Assignment, force: bool
    ) -> dict:
        try:
            report = self._analyze_once(submission, assignment, force)
        except AnalysisFailed as failure:
            try:
                self.submissions.update_status(submission, "analysis_failed")
            except SQLAlchemyError:
                self.session.rollback()
                log_event(
                    "submission_status_update_failed",
                    level=logging.ERROR,
                    submission_id=str(submission.id),
                    status="analysis_failed",
                )
            log_event(
                "submission_analysis_failed",
                level=logging.WARNING,
                submission_id=str(submission.id),
                assignment_id=str(assignment.id),
                error_code=failure.cause.code,
                error_service=failure.cause.service,
            )
            raise
        try:
            self.submissions.update_status(submission, "analyzed")
        except SQLAlchemyError:
            self.session.rollback()
            log_event(
                "submission_status_update_failed",
                level=logging.ERROR,
                submission_id=str(submission.id),
                status="analyzed",
            )
        log_event(
            "submission_analyzed",
            submission_id=str(submission.id),
            assignment_id=str(assignment.id),
            status=report.get("status"),
            success=report.get("success"),
        )
        return report

    def retry_analysis(self, user: User, submission_id: str) -> SubmissionView:
        submission = self._get_submission(submission_id)
        if not can_view_submission(user, submission):
            raise AppError(
                "ACCESS_DENIED",
                "Недостаточно прав для повторной проверки",
                403,
                service="gateway",
            )
        log_event(
            "analysis_retry_requested",
            submission_id=str(submission.id),
            user_id=str(user.id),
        )
        report = self._analyze(submission, submission.assignment, force=True)
        artifact = self._artifact_metadata(submission)
        return SubmissionView(
            submission=submission,
            artifact=artifact,
            report=report,
            warnings=[],
            can_retry=True,
        )

    def _artifact_metadata(self, submission: Submission) -> dict | None:
        try:
            return self.file_client.get_metadata(str(submission.artifact_id))
        except UpstreamError:
            return None

    def get_submission(self, user: User, submission_id: str) -> SubmissionView:
        submission = self._get_submission(submission_id)
        if not can_view_submission(user, submission):
            raise AppError(
                "ACCESS_DENIED",
                "Недостаточно прав для просмотра сдачи",
                403,
                service="gateway",
            )
        warnings: list[str] = []
        try:
            report = self.analysis_client.get_report(str(submission.id))
        except UpstreamError as error:
            report = None
            if error.code != "REPORT_NOT_FOUND":
                warnings.append(
                    "Сервис анализа недоступен: отчёт временно недоступен."
                )
                log_event(
                    "report_degraded",
                    level=logging.WARNING,
                    submission_id=str(submission.id),
                    error_code=error.code,
                )
        if report is not None and submission.status != "analyzed":
            report = None
            warnings.append(
                "Последняя проверка не удалась; предыдущий отчёт не считается актуальным."
            )
            log_event(
                "stale_report_suppressed",
                level=logging.WARNING,
                submission_id=str(submission.id),
                submission_status=submission.status,
            )
        artifact = None
        try:
            artifact = self.file_client.get_metadata(str(submission.artifact_id))
        except UpstreamError:
            warnings.append(
                "Сервис хранения недоступен: информация о файле временно недоступна."
            )
        log_event(
            "report_queried",
            submission_id=str(submission.id),
            user_id=str(user.id),
            degraded=bool(warnings),
        )
        return SubmissionView(
            submission=submission,
            artifact=artifact,
            report=report,
            warnings=warnings,
            can_retry=True,
        )

    def download_artifact(self, user: User, submission_id: str):
        submission = self._get_submission(submission_id)
        if not can_view_submission(user, submission):
            raise AppError(
                "ACCESS_DENIED",
                "Недостаточно прав для скачивания файла",
                403,
                service="gateway",
            )
        try:
            response = self.file_client.download(str(submission.artifact_id))
        except UpstreamError as error:
            if error.status_code == 404:
                raise AppError(
                    "ARTIFACT_NOT_FOUND",
                    "Артефакт не найден",
                    404,
                    service="file-service",
                ) from error
            raise AppError(
                "FILE_STORAGE_UNAVAILABLE",
                "Сервис хранения недоступен",
                503,
                service="file-service",
                retryable=True,
            ) from error
        log_event(
            "artifact_download_requested",
            submission_id=str(submission.id),
            artifact_id=str(submission.artifact_id),
            user_id=str(user.id),
        )
        return response

    # ---------- summary ----------

    def get_summary(self, user: User, assignment_id: str) -> SummaryView:
        assignment = self._get_assignment(assignment_id)
        if not can_view_summary(user, assignment):
            raise AppError(
                "ACCESS_DENIED",
                "Недостаточно прав для просмотра сводки",
                403,
                service="gateway",
            )
        submissions = [
            submission
            for submission in self.submissions.list_by_assignment(assignment.id)
            if can_view_submission(user, submission)
        ]
        reports_by_submission, warnings, degraded = self._load_assignment_reports(
            assignment.id
        )
        if degraded:
            warnings = [
                "Сервис анализа недоступен: сводка построена без отчётов."
            ]
            log_event(
                "degraded_summary",
                level=logging.WARNING,
                assignment_id=str(assignment.id),
            )

        top_ids = self._top_submission_ids(submissions, reports_by_submission)
        items = [
            SummaryItem(
                submission=submission,
                report=_report_for_submission(submission, reports_by_submission),
            )
            for submission in submissions
            if submission.id in top_ids
        ]
        items.sort(key=lambda item: item.submission.author.login)
        passed = sum(1 for item in items if item.report and item.report.get("success"))
        failed = sum(
            1
            for item in items
            if item.report and item.report.get("success") is False
        )
        log_event(
            "summary_queried",
            assignment_id=str(assignment.id),
            user_id=str(user.id),
            total=len(items),
            degraded=degraded,
        )
        return SummaryView(
            assignment=assignment,
            items=items,
            total=len(items),
            passed=passed,
            failed=failed,
            degraded=degraded,
            warnings=warnings,
        )

    # ---------- admin ----------

    def list_admin_data(self) -> dict:
        return {
            "users": self.users.list_all(),
            "groups": self.groups.list_all(),
            "assignments": self.assignments.list_all(),
        }

    def create_user(
        self,
        actor: User,
        login: str,
        password: str,
        role: str,
        group_ids: list[str],
    ) -> User:
        if not can_manage_users(actor):
            raise AppError("ACCESS_DENIED", "Недостаточно прав", 403, service="gateway")
        normalized = (login or "").strip().lower()
        if not LOGIN_RE.match(normalized):
            raise AppError(
                "VALIDATION_ERROR",
                "Логин: 3–64 символа, латиница, цифры, точка, дефис, подчёркивание",
                400,
                service="gateway",
            )
        if not password or len(password) < 6:
            raise AppError(
                "VALIDATION_ERROR",
                "Пароль должен быть не короче 6 символов",
                400,
                service="gateway",
            )
        try:
            role_value = Role(int(role))
        except (ValueError, TypeError):
            raise AppError(
                "VALIDATION_ERROR", "Некорректная роль", 400, service="gateway"
            )
        if self.users.get_by_login(normalized) is not None:
            raise AppError(
                "LOGIN_TAKEN", "Пользователь с таким логином уже существует", 409, service="gateway"
            )
        groups = self._groups_from_ids(group_ids)
        user = self.users.create(
            login=normalized,
            password_hash=generate_password_hash(password),
            role=role_value,
        )
        if groups:
            self.users.add_to_groups(user, groups)
        log_event(
            "user_created",
            created_user_id=str(user.id),
            actor_id=str(actor.id),
            role=int(role_value),
        )
        return user

    def create_group(self, actor: User, name: str) -> Group:
        if not can_manage_users(actor):
            raise AppError("ACCESS_DENIED", "Недостаточно прав", 403, service="gateway")
        normalized = (name or "").strip()
        if not normalized or len(normalized) > 128:
            raise AppError(
                "VALIDATION_ERROR",
                "Название группы должно быть от 1 до 128 символов",
                400,
                service="gateway",
            )
        if self.groups.get_by_name(normalized) is not None:
            raise AppError(
                "GROUP_TAKEN", "Группа с таким названием уже существует", 409, service="gateway"
            )
        group = self.groups.create(normalized)
        log_event("group_created", group_id=str(group.id), actor_id=str(actor.id))
        return group

    def create_assignment(
        self,
        actor: User,
        title: str,
        description: str,
        language: str,
        group_ids: list[str],
    ) -> Assignment:
        if not can_manage_assignments(actor):
            raise AppError("ACCESS_DENIED", "Недостаточно прав", 403, service="gateway")
        normalized_title = (title or "").strip()
        if not normalized_title or len(normalized_title) > 255:
            raise AppError(
                "VALIDATION_ERROR",
                "Название задания должно быть от 1 до 255 символов",
                400,
                service="gateway",
            )
        if language not in LANGUAGES:
            raise AppError(
                "VALIDATION_ERROR",
                "Язык должен быть rust, go, python, cpp или any",
                400,
                service="gateway",
            )
        groups = self._groups_from_ids(group_ids)
        assignment = self.assignments.create(
            title=normalized_title,
            description=description or "",
            language=language,
            created_by=actor.id,
            groups=groups,
        )
        log_event(
            "assignment_created",
            assignment_id=str(assignment.id),
            actor_id=str(actor.id),
            language=language,
        )
        return assignment

    def _groups_from_ids(self, group_ids: list[str]) -> list[Group]:
        parsed: list[uuid.UUID] = []
        for raw in group_ids:
            if not raw:
                continue
            try:
                parsed.append(uuid.UUID(str(raw)))
            except ValueError as error:
                raise AppError(
                    "VALIDATION_ERROR",
                    "Некорректный идентификатор группы",
                    400,
                    service="gateway",
                ) from error
        groups = self.groups.get_many(parsed)
        if len(groups) != len(set(parsed)):
            raise AppError(
                "VALIDATION_ERROR",
                "Одна или несколько групп не найдены",
                400,
                service="gateway",
            )
        return groups
