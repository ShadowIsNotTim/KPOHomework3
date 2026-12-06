from __future__ import annotations

import io
import uuid

import pytest

from common.timeutils import isoformat, utcnow
from gateway.app import create_app
from gateway.app.clients import UpstreamError
from gateway.app.repository import AssignmentRepository, GroupRepository, SubmissionRepository, UserRepository
from tests.zip_helpers import RUST_FILES, make_zip

TOKEN = "test-internal-token"


class FakeDownloadResponse:
    def __init__(self, data: bytes) -> None:
        self._data = data
        self.status_code = 200
        self.headers = {
            "Content-Type": "application/zip",
            "Content-Disposition": 'attachment; filename="work.zip"',
            "Content-Length": str(len(data)),
        }
        self.closed = False

    def iter_content(self, size: int):
        for offset in range(0, len(self._data), size):
            yield self._data[offset : offset + size]

    def close(self) -> None:
        self.closed = True


class FakeFileClient:
    def __init__(self) -> None:
        self.artifacts: dict[str, dict] = {}
        self.bytes: dict[str, bytes] = {}
        self.fail = False
        self.deleted: list[str] = []
        self.url_calls = 0

    def _check(self):
        if self.fail:
            raise UpstreamError(
                "FILE_SERVICE_UNAVAILABLE",
                "file-service is unavailable",
                503,
                service="file-service",
                retryable=True,
            )

    def upload(self, filename: str, data: bytes, content_type: str) -> dict:
        self._check()
        artifact_id = str(uuid.uuid4())
        artifact = {
            "artifact_id": artifact_id,
            "original_name": filename,
            "size_bytes": len(data),
            "size": len(data),
            "sha256": "0" * 64,
            "content_type": content_type,
            "created_at": isoformat(utcnow()),
        }
        self.artifacts[artifact_id] = artifact
        self.bytes[artifact_id] = data
        return artifact

    def get_metadata(self, artifact_id: str) -> dict:
        self._check()
        return self.artifacts[artifact_id]

    def get_url(self, artifact_id: str, ttl: int = 900) -> dict:
        self._check()
        self.url_calls += 1
        return {
            "artifact_id": artifact_id,
            "url": f"http://file-service.local/{artifact_id}?signature=x",
            "expires_in": ttl,
        }

    def delete(self, artifact_id: str) -> None:
        self.artifacts.pop(artifact_id, None)
        self.bytes.pop(artifact_id, None)
        self.deleted.append(artifact_id)

    def download(self, artifact_id: str):
        self._check()
        return FakeDownloadResponse(self.bytes[artifact_id])

    def health(self) -> dict:
        return {"status": "down" if self.fail else "up", "latency_ms": 1}


class FakeAnalysisClient:
    def __init__(self) -> None:
        self.reports: dict[str, dict] = {}
        self.calls: list[dict] = []
        self.down = False
        self.expire_next = False
        self.fail_next = False

    def _check(self):
        if self.down:
            raise UpstreamError(
                "ANALYSIS_UNAVAILABLE",
                "analysis is unavailable",
                503,
                service="analysis",
                retryable=True,
            )

    def analyze(
        self,
        submission_id: str,
        assignment_id: str,
        artifact_url: str,
        language: str,
        force: bool = False,
    ) -> dict:
        self._check()
        self.calls.append(
            {
                "submission_id": submission_id,
                "assignment_id": assignment_id,
                "language": language,
                "force": force,
            }
        )
        if self.expire_next:
            self.expire_next = False
            raise UpstreamError(
                "ARTIFACT_URL_EXPIRED",
                "presigned URL expired",
                410,
                service="analysis",
                retryable=True,
            )
        if self.fail_next:
            self.fail_next = False
            raise UpstreamError(
                "ANALYSIS_UNAVAILABLE",
                "analysis is unavailable",
                503,
                service="analysis",
                retryable=True,
            )
        if submission_id in self.reports and not force:
            return self.reports[submission_id]
        report = {
            "submission_id": submission_id,
            "assignment_id": assignment_id,
            "success": True,
            "status": "passed",
            "summary": "Все проверки пройдены (2/2).",
            "checks": [
                {"name": "file_present", "status": "passed", "message": "ok"},
                {"name": "source_files", "status": "passed", "message": "ok"},
            ],
            "found_build_files": ["Cargo.toml", "run.sh"],
            "created_at": isoformat(utcnow()),
        }
        self.reports[submission_id] = report
        return report

    def get_report(self, submission_id: str) -> dict:
        self._check()
        if submission_id not in self.reports:
            raise UpstreamError(
                "REPORT_NOT_FOUND",
                "report not found",
                404,
                service="analysis",
                retryable=False,
            )
        return self.reports[submission_id]

    def list_reports(self, assignment_id: str) -> list[dict]:
        self._check()
        return [
            report
            for report in self.reports.values()
            if report["assignment_id"] == assignment_id
        ]

    def health(self) -> dict:
        return {"status": "down" if self.down else "up", "latency_ms": 1}


@pytest.fixture()
def gateway():
    file_client = FakeFileClient()
    analysis_client = FakeAnalysisClient()
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "SECRET_KEY": "test-secret",
            "MAX_UPLOAD_MB": 10,
        },
        file_client=file_client,
        analysis_client=analysis_client,
    )
    result = app.test_cli_runner().invoke(args=["seed-demo"])
    assert result.exit_code == 0, result.output
    return app, file_client, analysis_client


def api_login(client, login: str, password: str | None = None) -> str:
    response = client.post(
        "/api/auth/login",
        json={"login": login, "password": password or login},
    )
    assert response.status_code == 200, response.get_json()
    return response.get_json()["csrf_token"]


def assignments(client) -> list[dict]:
    response = client.get("/api/assignments")
    assert response.status_code == 200
    return response.get_json()["assignments"]


def assignment_by_language(client, language: str) -> dict:
    for assignment in assignments(client):
        if assignment["language"] == language:
            return assignment
    raise AssertionError(f"assignment with language {language} not found")


def submit(
    client,
    token: str,
    assignment_id: str,
    content: bytes | None = None,
):
    return client.post(
        "/api/submissions",
        data={
            "assignment_id": assignment_id,
            "file": (
                io.BytesIO(content if content is not None else make_zip(RUST_FILES, prefix="project")),
                "work.zip",
            ),
        },
        headers={"X-CSRF-Token": token},
        content_type="multipart/form-data",
    )


def test_seed_and_login(gateway):
    app, _, _ = gateway
    client = app.test_client()

    bad = client.post("/api/auth/login", json={"login": "admin", "password": "wrong"})
    assert bad.status_code == 401
    assert bad.get_json()["error"]["code"] == "INVALID_CREDENTIALS"

    token = api_login(client, "admin")
    assert token
    me = client.get("/api/me")
    assert me.status_code == 200
    assert me.get_json()["user"]["role"] == 100
    assert len(assignments(client)) == 5

    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            users = UserRepository(session)
            assert users.count() == 7
            for login in (
                "admin",
                "teacher",
                "assistant1",
                "assistant2",
                "student1",
                "student2",
                "student3",
            ):
                assert users.get_by_login(login) is not None
            assert GroupRepository(session).count() == 2
            assert AssignmentRepository(session).count() == 5
        finally:
            session.close()


def test_seed_is_idempotent(gateway):
    app, _, _ = gateway
    second = app.test_cli_runner().invoke(args=["seed-demo"])
    assert second.exit_code == 0
    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            assert UserRepository(session).count() == 7
            assert GroupRepository(session).count() == 2
            assert AssignmentRepository(session).count() == 5
        finally:
            session.close()


def test_student_submits_and_reads_report(gateway):
    app, file_client, analysis_client = gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")

    response = submit(client, token, assignment["id"])
    assert response.status_code == 201, response.get_json()
    payload = response.get_json()
    submission_id = payload["submission"]["id"]
    assert payload["submission"]["status"] == "analyzed"
    assert payload["report"]["success"] is True
    assert len(analysis_client.calls) == 1
    assert analysis_client.calls[0]["language"] == "rust"
    assert file_client.artifacts

    detail = client.get(f"/api/submissions/{submission_id}")
    assert detail.status_code == 200
    body = detail.get_json()
    assert body["report"]["status"] == "passed"
    assert body["artifact"]["original_name"] == "work.zip"
    assert body["warnings"] == []

    page = client.get(f"/submissions/{submission_id}")
    assert page.status_code == 200
    assert "Сборка пройдена".encode() in page.data

    download = client.get(f"/submissions/{submission_id}/artifact")
    assert download.status_code == 200
    assert download.data == file_client.bytes[body["artifact"]["artifact_id"]]


def test_access_matrix(gateway):
    app, _, _ = gateway
    student1 = app.test_client()
    token1 = api_login(student1, "student1")
    assignment = assignment_by_language(student1, "rust")
    created = submit(student1, token1, assignment["id"])
    submission_id = created.get_json()["submission"]["id"]

    student2 = app.test_client()
    api_login(student2, "student2")
    denied = student2.get(f"/api/submissions/{submission_id}")
    assert denied.status_code == 403
    assert denied.get_json()["error"]["code"] == "ACCESS_DENIED"

    teacher = app.test_client()
    api_login(teacher, "teacher")
    assert teacher.get(f"/api/submissions/{submission_id}").status_code == 200
    assert teacher.get(f"/api/assignments/{assignment['id']}/reports").status_code == 200

    assistant = app.test_client()
    api_login(assistant, "assistant1")
    assert assistant.get(f"/api/submissions/{submission_id}").status_code == 200
    assert assistant.get(f"/api/assignments/{assignment['id']}/reports").status_code == 200

    admin = app.test_client()
    api_login(admin, "admin")
    assert admin.get(f"/api/submissions/{submission_id}").status_code == 200

    forbidden_summary = student1.get(
        f"/api/assignments/{assignment['id']}/reports"
    )
    assert forbidden_summary.status_code == 403


def test_teacher_summary(gateway):
    app, _, analysis_client = gateway
    student1 = app.test_client()
    token1 = api_login(student1, "student1")
    assignment = assignment_by_language(student1, "rust")
    first = submit(student1, token1, assignment["id"]).get_json()["submission"]["id"]

    student2 = app.test_client()
    token2 = api_login(student2, "student2")
    second = submit(student2, token2, assignment["id"]).get_json()["submission"]["id"]

    # student1 already has a green attempt; this later red attempt must not replace it.
    third = submit(student1, token1, assignment["id"]).get_json()["submission"]["id"]
    analysis_client.reports[third]["success"] = False
    analysis_client.reports[third]["status"] = "failed"

    # Make student2's only attempt red to check counters.
    analysis_client.reports[second]["success"] = False
    analysis_client.reports[second]["status"] = "failed"

    teacher = app.test_client()
    api_login(teacher, "teacher")
    response = teacher.get(f"/api/assignments/{assignment['id']}/reports")
    assert response.status_code == 200
    summary = response.get_json()
    assert summary["total"] == 2
    assert summary["passed"] == 1
    assert summary["failed"] == 1
    assert summary["degraded"] is False
    assert {item["submission_id"] for item in summary["items"]} == {first, second}

    alias = teacher.get(f"/assignments/{assignment['id']}/reports.json")
    assert alias.status_code == 200
    assert alias.is_json
    assert alias.get_json()["total"] == 2

    page = teacher.get(f"/assignments/{assignment['id']}/reports")
    page_html = page.get_data(as_text=True)
    assert page.status_code == 200
    assert "Сводка по заданию" in page_html
    assert "filter-form" not in page_html
    assert third not in page_html

    full_page = teacher.get(
        f"/assignments/{assignment['id']}?student=student2"
    ).get_data(as_text=True)
    assert first not in full_page
    assert second in full_page
    assert "filter-form" in full_page


def test_degraded_summary_and_health(gateway):
    app, _, analysis_client = gateway
    student = app.test_client()
    token = api_login(student, "student1")
    assignment = assignment_by_language(student, "rust")
    submit(student, token, assignment["id"])

    analysis_client.down = True
    teacher = app.test_client()
    api_login(teacher, "teacher")
    response = teacher.get(f"/api/assignments/{assignment['id']}/reports")
    assert response.status_code == 200
    summary = response.get_json()
    assert summary["degraded"] is True
    assert summary["passed"] == 0
    assert summary["failed"] == 0
    assert summary["warnings"]
    assert summary["items"][0]["report"] is None

    health = teacher.get("/api/health")
    assert health.status_code == 200
    assert health.get_json()["status"] == "degraded"
    assert teacher.get("/health/ready").status_code == 200


def test_analysis_down_saves_submission_and_retry_works(gateway):
    app, _, analysis_client = gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")
    analysis_client.down = True

    failed = submit(client, token, assignment["id"])
    assert failed.status_code == 503
    error = failed.get_json()["error"]
    assert error["code"] == "ANALYSIS_UNAVAILABLE"
    assert error["service"] == "analysis"
    submission_id = error["submission_id"]

    detail = client.get(f"/api/submissions/{submission_id}")
    assert detail.status_code == 200
    body = detail.get_json()
    assert body["submission"]["status"] == "analysis_failed"
    assert body["report"] is None
    assert body["warnings"]

    analysis_client.down = False
    retried = client.post(
        f"/api/submissions/{submission_id}/analysis",
        headers={"X-CSRF-Token": token},
    )
    assert retried.status_code == 200, retried.get_json()
    assert retried.get_json()["submission"]["status"] == "analyzed"
    assert retried.get_json()["report"]["success"] is True


def test_file_down_does_not_create_submission(gateway):
    app, file_client, _ = gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")
    file_client.fail = True

    response = submit(client, token, assignment["id"])
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "FILE_STORAGE_UNAVAILABLE"

    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            assert SubmissionRepository(session).count() == 0
        finally:
            session.close()


def test_invalid_archive_and_csrf(gateway):
    app, file_client, _ = gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")

    invalid = submit(client, token, assignment["id"], b"not a zip")
    assert invalid.status_code == 400
    assert invalid.get_json()["error"]["code"] == "INVALID_ARCHIVE"
    assert file_client.artifacts == {}

    no_csrf = client.post(
        "/api/submissions",
        data={
            "assignment_id": assignment["id"],
            "file": (io.BytesIO(make_zip(RUST_FILES)), "work.zip"),
        },
        content_type="multipart/form-data",
    )
    assert no_csrf.status_code == 400
    assert no_csrf.get_json()["error"]["code"] == "CSRF_INVALID"


def test_expired_artifact_url_is_retried_once(gateway):
    app, file_client, analysis_client = gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")
    analysis_client.expire_next = True

    response = submit(client, token, assignment["id"])
    assert response.status_code == 201, response.get_json()
    assert response.get_json()["report"]["success"] is True
    assert len(analysis_client.calls) == 2
    assert file_client.url_calls == 2


def test_bootstrap_admin_from_env():
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "SECRET_KEY": "test-secret",
            "BOOTSTRAP_ADMIN_LOGIN": "root",
            "BOOTSTRAP_ADMIN_PASSWORD": "rootpass",
        },
        file_client=FakeFileClient(),
        analysis_client=FakeAnalysisClient(),
    )
    runner = app.test_cli_runner()
    first = runner.invoke(args=["ensure-admin"])
    assert first.exit_code == 0
    second = runner.invoke(args=["ensure-admin"])
    assert second.exit_code == 0
    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            assert UserRepository(session).count() == 1
            user = UserRepository(session).get_by_login("root")
            assert user is not None
            assert user.role == 100
        finally:
            session.close()


def test_non_student_cannot_submit(gateway):
    app, file_client, _ = gateway
    teacher = app.test_client()
    token = api_login(teacher, "teacher")
    assignment = assignment_by_language(teacher, "rust")
    response = submit(teacher, token, assignment["id"])
    assert response.status_code == 403
    assert response.get_json()["error"]["code"] == "ACCESS_DENIED"
    assert file_client.artifacts == {}


def test_assignment_page_shows_latest_successful_attempt(gateway):
    app, _, analysis_client = gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")

    first = submit(client, token, assignment["id"]).get_json()["submission"]["id"]
    second = submit(client, token, assignment["id"]).get_json()["submission"]["id"]
    analysis_client.reports[second]["success"] = False
    analysis_client.reports[second]["status"] = "failed"

    page = client.get(f"/assignments/{assignment['id']}")
    html = page.get_data(as_text=True)
    assert page.status_code == 200
    assert first in html
    assert second in html
    assert "Ваши попытки" in html

    def row_for(submission_id: str) -> str:
        position = html.index(submission_id)
        start = html.rfind("<tr>", 0, position)
        end = html.find("</tr>", position)
        return html[start:end]

    assert "В сводке" in row_for(first)
    assert "В сводке" not in row_for(second)
    assert "OK" in row_for(first)

    passed_html = client.get(
        f"/assignments/{assignment['id']}?status=passed"
    ).get_data(as_text=True)
    assert first in passed_html
    assert second not in passed_html

    failed_html = client.get(
        f"/assignments/{assignment['id']}?status=failed"
    ).get_data(as_text=True)
    assert first not in failed_html
    assert second in failed_html


def test_assignment_page_paginates_attempts(gateway):
    app, _, _ = gateway
    app.config["ASSIGNMENT_PAGE_SIZE"] = 2
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")

    first = submit(client, token, assignment["id"]).get_json()["submission"]["id"]
    second = submit(client, token, assignment["id"]).get_json()["submission"]["id"]
    third = submit(client, token, assignment["id"]).get_json()["submission"]["id"]

    page1 = client.get(f"/assignments/{assignment['id']}").get_data(as_text=True)
    assert third in page1
    assert second in page1
    assert first not in page1
    assert "Страница 1 из 2" in page1

    page2 = client.get(
        f"/assignments/{assignment['id']}?page=2"
    ).get_data(as_text=True)
    assert first in page2
    assert second not in page2
    assert third not in page2
    assert "Страница 2 из 2" in page2


def test_assignment_page_falls_back_to_latest_when_no_success(gateway):
    app, _, analysis_client = gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")

    first = submit(client, token, assignment["id"]).get_json()["submission"]["id"]
    second = submit(client, token, assignment["id"]).get_json()["submission"]["id"]
    for submission_id in (first, second):
        analysis_client.reports[submission_id]["success"] = False
        analysis_client.reports[submission_id]["status"] = "failed"

    page = client.get(f"/assignments/{assignment['id']}")
    html = page.get_data(as_text=True)
    assert page.status_code == 200
    assert first in html
    assert second in html
    assert "FAIL" in html

    def row_for(submission_id: str) -> str:
        position = html.index(submission_id)
        start = html.rfind("<tr>", 0, position)
        end = html.find("</tr>", position)
        return html[start:end]

    assert "В сводке" not in row_for(first)
    assert "В сводке" in row_for(second)


def test_static_assets_do_not_need_database(gateway, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    from gateway.app.repository import UserRepository

    app, _, _ = gateway
    client = app.test_client()
    api_login(client, "student1")

    def broken_get(self, user_id):
        raise SQLAlchemyError("database is down")

    monkeypatch.setattr(UserRepository, "get", broken_get)
    response = client.get("/static/style.css")
    assert response.status_code == 200
    assert response.data


def test_html_pages_and_admin_guard(gateway):
    app, _, _ = gateway
    client = app.test_client()
    login = client.post(
        "/login", data={"login": "student1", "password": "student1"}
    )
    assert login.status_code == 302
    page = client.get("/assignments")
    assert page.status_code == 200
    assignment_id = assignment_by_language(client, "rust")["id"]
    detail = client.get(f"/assignments/{assignment_id}")
    assert detail.status_code == 200
    assert "Загрузить сдачу".encode() in detail.data
    assert client.get("/admin/users").status_code == 403


def test_admin_creates_group_and_user_via_html(gateway):
    app, _, _ = gateway
    client = app.test_client()
    token = api_login(client, "admin")

    created_group = client.post(
        "/admin/groups",
        data={"name": "NEW-GROUP"},
        headers={"X-CSRF-Token": token},
    )
    assert created_group.status_code == 302

    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            group = GroupRepository(session).get_by_name("NEW-GROUP")
            assert group is not None
            group_id = str(group.id)
        finally:
            session.close()

    created_user = client.post(
        "/admin/users",
        data={
            "login": "student4",
            "password": "student4",
            "role": "10",
            "group_ids": [group_id],
        },
        headers={"X-CSRF-Token": token},
    )
    assert created_user.status_code == 302

    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            user = UserRepository(session).get_by_login("student4")
            assert user is not None
            assert [group.name for group in user.groups] == ["NEW-GROUP"]
        finally:
            session.close()
