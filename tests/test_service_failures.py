"""Failure-isolation tests: one business service is down, the rest must behave."""
from __future__ import annotations

import uuid

import pytest

from gateway.app import create_app
from gateway.app.repository import SubmissionRepository
from tests.test_gateway import (
    FakeAnalysisClient,
    FakeFileClient,
    api_login,
    assignment_by_language,
    submit,
)

TOKEN = "test-internal-token"


@pytest.fixture()
def failure_gateway():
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


def test_file_service_down_does_not_create_submission(failure_gateway):
    app, file_client, _ = failure_gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")
    file_client.fail = True

    response = submit(client, token, assignment["id"])
    assert response.status_code == 503
    error = response.get_json()["error"]
    assert error["code"] == "FILE_STORAGE_UNAVAILABLE"
    assert error["service"] == "file-service"
    assert "submission_id" not in error

    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            assert SubmissionRepository(session).count() == 0
        finally:
            session.close()


def test_analysis_down_keeps_submission_and_degrades_reads(failure_gateway):
    app, _, analysis_client = failure_gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")
    analysis_client.down = True

    response = submit(client, token, assignment["id"])
    assert response.status_code == 503
    error = response.get_json()["error"]
    assert error["code"] == "ANALYSIS_UNAVAILABLE"
    assert error["submission_id"]
    submission_id = error["submission_id"]

    with app.app_context():
        session = app.extensions["session_factory"]()
        try:
            submission = SubmissionRepository(session).get(uuid.UUID(submission_id))
            assert submission is not None
            assert submission.status == "analysis_failed"
        finally:
            session.close()

    detail = client.get(f"/api/submissions/{submission_id}")
    assert detail.status_code == 200
    assert detail.get_json()["report"] is None
    assert detail.get_json()["warnings"]

    teacher = app.test_client()
    api_login(teacher, "teacher")
    summary = teacher.get(f"/api/assignments/{assignment['id']}/reports")
    assert summary.status_code == 200
    body = summary.get_json()
    assert body["degraded"] is True
    assert body["total"] == 1
    assert body["items"][0]["report"] is None

    health = teacher.get("/api/health")
    assert health.status_code == 200
    assert health.get_json()["status"] == "degraded"
    assert teacher.get("/health/ready").status_code == 200

    analysis_client.down = False
    retried = client.post(
        f"/api/submissions/{submission_id}/analysis",
        headers={"X-CSRF-Token": token},
    )
    assert retried.status_code == 200
    assert retried.get_json()["submission"]["status"] == "analyzed"
    assert retried.get_json()["report"]["success"] is True


def test_failed_force_retry_does_not_expose_stale_report(failure_gateway):
    app, _, analysis_client = failure_gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")
    created = submit(client, token, assignment["id"])
    submission_id = created.get_json()["submission"]["id"]

    analysis_client.fail_next = True
    failed_retry = client.post(
        f"/api/submissions/{submission_id}/analysis",
        headers={"X-CSRF-Token": token},
    )
    assert failed_retry.status_code == 503

    detail = client.get(f"/api/submissions/{submission_id}")
    body = detail.get_json()
    assert body["submission"]["status"] == "analysis_failed"
    assert body["report"] is None
    assert any("предыдущий отчёт" in warning for warning in body["warnings"])

    teacher = app.test_client()
    api_login(teacher, "teacher")
    summary = teacher.get(
        f"/api/assignments/{assignment['id']}/reports"
    ).get_json()
    assert summary["total"] == 1
    assert summary["passed"] == 0
    assert summary["failed"] == 0
    assert summary["items"][0]["report"] is None

    recovered = client.post(
        f"/api/submissions/{submission_id}/analysis",
        headers={"X-CSRF-Token": token},
    )
    assert recovered.status_code == 200
    assert recovered.get_json()["submission"]["status"] == "analyzed"
    assert recovered.get_json()["report"]["success"] is True


def test_file_metadata_down_degrades_submission_read(failure_gateway):
    app, file_client, _ = failure_gateway
    client = app.test_client()
    token = api_login(client, "student1")
    assignment = assignment_by_language(client, "rust")
    created = submit(client, token, assignment["id"])
    submission_id = created.get_json()["submission"]["id"]

    file_client.fail = True
    detail = client.get(f"/api/submissions/{submission_id}")
    assert detail.status_code == 200
    body = detail.get_json()
    assert body["artifact"] is None
    assert body["report"]["success"] is True
    assert body["warnings"]

    download = client.get(f"/submissions/{submission_id}/artifact")
    assert download.status_code == 503
