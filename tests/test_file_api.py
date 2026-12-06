from __future__ import annotations

import io

import pytest

from file_service.app import create_app

TOKEN = "test-internal-token"
HEADERS = {"X-Internal-Token": TOKEN}


class FakeBody:
    def __init__(self, data: bytes) -> None:
        self._data = data

    def iter_chunks(self, size: int):
        for offset in range(0, len(self._data), size):
            yield self._data[offset : offset + size]

    def close(self) -> None:
        pass


class FakeStorage:
    def __init__(self) -> None:
        self.objects: dict[str, tuple[bytes, str]] = {}
        self.bucket_ok = True

    def put_object(self, key: str, data: bytes, content_type: str) -> None:
        self.objects[key] = (data, content_type)

    def presigned_get_url(self, key: str, ttl_seconds: int) -> str:
        return f"http://s3.local/{key}?expires={ttl_seconds}"

    def get_object(self, key: str):
        data, content_type = self.objects[key]
        return {
            "Body": FakeBody(data),
            "ContentLength": len(data),
            "ContentType": content_type,
        }

    def delete_object(self, key: str) -> None:
        self.objects.pop(key, None)

    def head_bucket(self) -> None:
        if not self.bucket_ok:
            raise RuntimeError("S3 is down")


@pytest.fixture()
def file_app():
    storage = FakeStorage()
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "MAX_UPLOAD_MB": 10,
        },
        storage=storage,
    )
    return app, storage


def upload(client, content: bytes = b"PK\x03\x04test", filename: str = "work.zip"):
    return client.post(
        "/internal/artifacts",
        data={"file": (io.BytesIO(content), filename)},
        headers=HEADERS,
        content_type="multipart/form-data",
    )


def test_upload_metadata_url_download_delete(file_app):
    app, storage = file_app
    client = app.test_client()

    response = upload(client)
    assert response.status_code == 201, response.get_json()
    artifact = response.get_json()
    artifact_id = artifact["artifact_id"]
    assert artifact["original_name"] == "work.zip"
    assert artifact["size_bytes"] == len(b"PK\x03\x04test")
    assert len(artifact["sha256"]) == 64
    assert len(storage.objects) == 1

    metadata = client.get(f"/internal/artifacts/{artifact_id}", headers=HEADERS)
    assert metadata.status_code == 200
    assert metadata.get_json()["artifact_id"] == artifact_id

    url = client.get(f"/internal/artifacts/{artifact_id}/url?ttl=5", headers=HEADERS)
    assert url.status_code == 200
    assert url.get_json()["expires_in"] == 60

    download = client.get(f"/internal/artifacts/{artifact_id}/download", headers=HEADERS)
    assert download.status_code == 200
    assert download.data == b"PK\x03\x04test"
    assert "work.zip" in download.headers["Content-Disposition"]

    deleted = client.delete(f"/internal/artifacts/{artifact_id}", headers=HEADERS)
    assert deleted.status_code == 204
    assert storage.objects == {}
    missing = client.get(f"/internal/artifacts/{artifact_id}", headers=HEADERS)
    assert missing.status_code == 404


def test_file_service_requires_internal_token(file_app):
    app, _ = file_app
    response = app.test_client().post(
        "/internal/artifacts",
        data={"file": (io.BytesIO(b"x"), "x.zip")},
        content_type="multipart/form-data",
    )
    assert response.status_code == 401
    assert response.get_json()["error"]["code"] == "INTERNAL_UNAUTHORIZED"


def test_file_service_rejects_oversized_file():
    app = create_app(
        {
            "TESTING": True,
            "DATABASE_URL": "sqlite://",
            "INTERNAL_TOKEN": TOKEN,
            "MAX_UPLOAD_MB": 1,
            "MAX_CONTENT_LENGTH": 3 * 1024 * 1024,
        },
        storage=FakeStorage(),
    )
    response = upload(app.test_client(), b"a" * (1024 * 1024 + 10))
    assert response.status_code == 413
    assert response.get_json()["error"]["code"] == "FILE_TOO_LARGE"


def test_file_readiness_checks_s3(file_app):
    app, storage = file_app
    client = app.test_client()
    assert client.get("/health").status_code == 200
    assert client.get("/health/ready").status_code == 200

    storage.bucket_ok = False
    down = client.get("/health/ready")
    assert down.status_code == 503
    assert down.get_json()["status"] == "not_ready"


def test_empty_artifact_is_stored_and_analyzed_later(file_app):
    app, _ = file_app
    response = upload(app.test_client(), b"")
    assert response.status_code == 201
    assert response.get_json()["size_bytes"] == 0
