from __future__ import annotations

import uuid

import pytest

from analysis.app import create_app
from common.errors import AppError
from tests.zip_helpers import RUST_FILES, make_zip

TOKEN = "test-internal-token"
HEADERS = {"X-Internal-Token": TOKEN}


class FakeDownloader:
    def __init__(self, data: bytes) -> None:
        self.data = data
        self.calls = 0
        self.error: Exception | None = None

    def download(self, url: str) -> bytes:
        self.calls += 1
        if self.error:
            raise self.error
        return self.data


@pytest.fixture()
def analysis_app():
    downloader = FakeDownloader(make_zip(RUST_FILES, prefix="project"))
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "MAX_UPLOAD_MB": 10,
        },
        downloader=downloader,
    )
    return app, downloader


def payload(submission_id: str, assignment_id: str, **overrides):
    body = {
        "submission_id": submission_id,
        "assignment_id": assignment_id,
        "artifact_url": "http://artifact.local/artifacts/1?signature=x",
        "profile": {"language": "rust"},
        "force": False,
    }
    body.update(overrides)
    return body


def test_analysis_creates_report_and_is_idempotent(analysis_app):
    app, downloader = analysis_app
    client = app.test_client()
    submission_id = str(uuid.uuid4())
    assignment_id = str(uuid.uuid4())

    response = client.post(
        "/internal/analyses", json=payload(submission_id, assignment_id), headers=HEADERS
    )
    assert response.status_code == 200, response.get_json()
    report = response.get_json()["report"]
    assert report["success"] is True
    assert report["status"] == "passed"
    assert report["submission_id"] == submission_id
    assert len(report["checks"]) == 10
    assert downloader.calls == 1

    again = client.post(
        "/internal/analyses", json=payload(submission_id, assignment_id), headers=HEADERS
    )
    assert again.status_code == 200
    assert again.get_json()["report"]["created_at"] == report["created_at"]
    assert downloader.calls == 1


def test_force_reanalyses(analysis_app):
    app, downloader = analysis_app
    client = app.test_client()
    submission_id = str(uuid.uuid4())
    assignment_id = str(uuid.uuid4())
    first = client.post(
        "/internal/analyses", json=payload(submission_id, assignment_id), headers=HEADERS
    )
    second = client.post(
        "/internal/analyses",
        json=payload(submission_id, assignment_id, force=True),
        headers=HEADERS,
    )
    assert first.status_code == 200
    assert second.status_code == 200
    assert downloader.calls == 2


def test_report_read_and_list(analysis_app):
    app, _ = analysis_app
    client = app.test_client()
    submission_id = str(uuid.uuid4())
    assignment_id = str(uuid.uuid4())
    client.post(
        "/internal/analyses", json=payload(submission_id, assignment_id), headers=HEADERS
    )

    one = client.get(f"/internal/reports/{submission_id}", headers=HEADERS)
    assert one.status_code == 200
    assert one.get_json()["report"]["submission_id"] == submission_id

    many = client.get(
        f"/internal/reports?assignment_id={assignment_id}", headers=HEADERS
    )
    assert many.status_code == 200
    assert len(many.get_json()["reports"]) == 1

    missing = client.get(f"/internal/reports/{uuid.uuid4()}", headers=HEADERS)
    assert missing.status_code == 404
    assert missing.get_json()["error"]["code"] == "REPORT_NOT_FOUND"


def test_internal_token_is_required(analysis_app):
    app, _ = analysis_app
    response = app.test_client().post(
        "/internal/analyses", json=payload(str(uuid.uuid4()), str(uuid.uuid4()))
    )
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "INTERNAL_UNAUTHORIZED"


def test_invalid_request_is_rejected(analysis_app):
    app, _ = analysis_app
    client = app.test_client()
    response = client.post(
        "/internal/analyses",
        json={"submission_id": "not-a-uuid"},
        headers=HEADERS,
    )
    assert response.status_code == 400
    assert response.get_json()["error"]["code"] == "VALIDATION_ERROR"

    bad_language = client.post(
        "/internal/analyses",
        json=payload(str(uuid.uuid4()), str(uuid.uuid4()), profile={"language": "java"}),
        headers=HEADERS,
    )
    assert bad_language.status_code == 400


def test_expired_artifact_url_is_mapped_to_410(analysis_app):
    app, downloader = analysis_app
    downloader.error = AppError(
        "ARTIFACT_URL_EXPIRED",
        "expired",
        410,
        service="analysis",
        retryable=True,
    )
    response = app.test_client().post(
        "/internal/analyses",
        json=payload(str(uuid.uuid4()), str(uuid.uuid4())),
        headers=HEADERS,
    )
    assert response.status_code == 410
    assert response.get_json()["error"]["code"] == "ARTIFACT_URL_EXPIRED"


def test_database_failure_returns_503(analysis_app, monkeypatch):
    from sqlalchemy.exc import SQLAlchemyError

    from analysis.app.repository import ReportRepository

    def broken_upsert(self, report):
        raise SQLAlchemyError("database is down")

    monkeypatch.setattr(ReportRepository, "upsert", broken_upsert)
    response = analysis_app[0].test_client().post(
        "/internal/analyses",
        json=payload(str(uuid.uuid4()), str(uuid.uuid4())),
        headers=HEADERS,
    )
    assert response.status_code == 503
    assert response.get_json()["error"]["code"] == "DATABASE_UNAVAILABLE"


def test_archive_limits_are_applied_from_config():
    downloader = FakeDownloader(make_zip(RUST_FILES, prefix="project"))
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "MAX_ARCHIVE_FILES": 2,
        },
        downloader=downloader,
    )
    response = app.test_client().post(
        "/internal/analyses",
        json=payload(str(uuid.uuid4()), str(uuid.uuid4())),
        headers=HEADERS,
    )
    report = response.get_json()["report"]
    safe_archive = next(
        check for check in report["checks"] if check["name"] == "safe_archive"
    )
    assert safe_archive["status"] == "failed"
    assert "лимит 2" in safe_archive["message"]


def test_uncompressed_size_limit_is_applied_from_config():
    files = dict(RUST_FILES)
    files["large.bin"] = b"\0" * (2 * 1024 * 1024)
    downloader = FakeDownloader(make_zip(files))
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "MAX_UNCOMPRESSED_MB": 1,
            "MAX_COMPRESSION_RATIO": 1000,
        },
        downloader=downloader,
    )
    response = app.test_client().post(
        "/internal/analyses",
        json=payload(str(uuid.uuid4()), str(uuid.uuid4())),
        headers=HEADERS,
    )
    report = response.get_json()["report"]
    safe_archive = next(
        check for check in report["checks"] if check["name"] == "safe_archive"
    )
    assert safe_archive["status"] == "failed"
    assert "1048576" in safe_archive["message"]


def test_compression_ratio_is_applied_from_config():
    files = dict(RUST_FILES)
    files["large.txt"] = b"\0" * (3 * 1024 * 1024)
    downloader = FakeDownloader(make_zip(files))
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "MAX_COMPRESSION_RATIO": 1,
        },
        downloader=downloader,
    )
    response = app.test_client().post(
        "/internal/analyses",
        json=payload(str(uuid.uuid4()), str(uuid.uuid4())),
        headers=HEADERS,
    )
    report = response.get_json()["report"]
    safe_archive = next(
        check for check in report["checks"] if check["name"] == "safe_archive"
    )
    assert safe_archive["status"] == "failed"
    assert "1:1" in safe_archive["message"]


def test_analysis_health(analysis_app):
    app, _ = analysis_app
    client = app.test_client()
    assert client.get("/health").status_code == 200
    ready = client.get("/health/ready")
    assert ready.status_code == 200
    assert ready.get_json()["status"] == "ready"
