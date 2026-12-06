"""Internal File service API."""
from __future__ import annotations

import hashlib
import logging
import uuid
from urllib.parse import quote

from botocore.exceptions import BotoCoreError, ClientError
from flask import Blueprint, Response, current_app, g, jsonify, request, stream_with_context
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from common.errors import AppError
from common.logging_utils import log_event
from common.timeutils import utcnow

from .models import Artifact
from .repository import ArtifactRepository
from .storage import storage_error

bp = Blueprint("internal", __name__)


def _parse_artifact_id(raw: str) -> uuid.UUID:
    try:
        return uuid.UUID(raw)
    except (ValueError, TypeError):
        raise AppError(
            "ARTIFACT_NOT_FOUND",
            "Artifact not found",
            404,
            service="file-service",
        )


def _clean_filename(raw: str | None) -> str:
    name = (raw or "submission.zip").replace("\\", "/").split("/")[-1]
    name = name.replace("\x00", "").strip()
    return (name or "submission.zip")[:255]


@bp.post("/internal/artifacts")
def upload_artifact():
    upload = request.files.get("file")
    if upload is None:
        raise AppError(
            "FILE_REQUIRED",
            "Multipart field 'file' is required",
            400,
            service="file-service",
        )

    data = upload.read()
    max_bytes = int(current_app.config["MAX_UPLOAD_MB"]) * 1024 * 1024
    if len(data) > max_bytes:
        raise AppError(
            "FILE_TOO_LARGE",
            f"File exceeds {current_app.config['MAX_UPLOAD_MB']} MB",
            413,
            service="file-service",
        )

    artifact_id = uuid.uuid4()
    s3_key = f"artifacts/{artifact_id}"
    original_name = _clean_filename(upload.filename)
    content_type = (upload.mimetype or "application/zip")[:128]
    digest = hashlib.sha256(data).hexdigest()
    storage = current_app.extensions["storage"]

    try:
        storage.put_object(s3_key, data, content_type)
    except (BotoCoreError, ClientError) as error:
        log_event(
            "artifact_store_failed",
            level=logging.ERROR,
            artifact_id=str(artifact_id),
            error_type=type(error).__name__,
        )
        raise storage_error() from error

    artifact = Artifact(
        id=artifact_id,
        s3_key=s3_key,
        original_name=original_name,
        size_bytes=len(data),
        sha256=digest,
        content_type=content_type,
        created_at=utcnow(),
    )
    try:
        ArtifactRepository(g.db).add(artifact)
    except SQLAlchemyError as error:
        log_event(
            "artifact_metadata_save_failed",
            level=logging.ERROR,
            artifact_id=str(artifact_id),
            error_type=type(error).__name__,
        )
        g.db.rollback()
        try:
            storage.delete_object(s3_key)
        except Exception:
            log_event(
                "artifact_compensation_failed",
                level=logging.ERROR,
                artifact_id=str(artifact_id),
            )
        raise AppError(
            "DATABASE_UNAVAILABLE",
            "Could not persist artifact metadata",
            503,
            service="file-service",
            retryable=True,
        ) from error

    log_event(
        "artifact_uploaded",
        artifact_id=str(artifact.id),
        size_bytes=artifact.size_bytes,
        content_type=artifact.content_type,
    )
    payload = artifact.to_dict()
    return jsonify(payload), 201


@bp.get("/internal/artifacts/<artifact_id>")
def get_artifact(artifact_id: str):
    artifact = ArtifactRepository(g.db).get(_parse_artifact_id(artifact_id))
    if artifact is None:
        raise AppError(
            "ARTIFACT_NOT_FOUND",
            "Artifact not found",
            404,
            service="file-service",
        )
    return jsonify(artifact.to_dict())


@bp.get("/internal/artifacts/<artifact_id>/url")
def get_artifact_url(artifact_id: str):
    artifact = ArtifactRepository(g.db).get(_parse_artifact_id(artifact_id))
    if artifact is None:
        raise AppError(
            "ARTIFACT_NOT_FOUND",
            "Artifact not found",
            404,
            service="file-service",
        )

    default_ttl = int(current_app.config["PRESIGN_TTL_SECONDS"])
    ttl = request.args.get("ttl", default=default_ttl, type=int) or default_ttl
    ttl = max(60, min(ttl, 1800))
    try:
        url = current_app.extensions["storage"].presigned_get_url(artifact.s3_key, ttl)
    except (BotoCoreError, ClientError) as error:
        log_event(
            "artifact_presign_failed",
            level=logging.ERROR,
            artifact_id=str(artifact.id),
            error_type=type(error).__name__,
        )
        raise storage_error() from error

    return jsonify(
        {
            "artifact_id": str(artifact.id),
            "url": url,
            "expires_in": ttl,
        }
    )


@bp.get("/internal/artifacts/<artifact_id>/download")
def download_artifact(artifact_id: str):
    artifact = ArtifactRepository(g.db).get(_parse_artifact_id(artifact_id))
    if artifact is None:
        raise AppError(
            "ARTIFACT_NOT_FOUND",
            "Artifact not found",
            404,
            service="file-service",
        )

    storage = current_app.extensions["storage"]
    try:
        obj = storage.get_object(artifact.s3_key)
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", ""))
        if code in {"404", "NoSuchKey", "NotFound"}:
            raise AppError(
                "ARTIFACT_OBJECT_MISSING",
                "Artifact bytes are missing from storage",
                404,
                service="file-service",
                retryable=False,
            ) from error
        log_event(
            "artifact_read_failed",
            level=logging.ERROR,
            artifact_id=str(artifact.id),
            error_type=type(error).__name__,
        )
        raise storage_error() from error
    except BotoCoreError as error:
        log_event(
            "artifact_read_failed",
            level=logging.ERROR,
            artifact_id=str(artifact.id),
            error_type=type(error).__name__,
        )
        raise storage_error() from error

    body = obj["Body"]

    def generate():
        try:
            for chunk in body.iter_chunks(64 * 1024):
                yield chunk
        finally:
            body.close()

    response = Response(stream_with_context(generate()), mimetype=artifact.content_type)
    response.headers["Content-Length"] = str(artifact.size_bytes)
    ascii_name = "".join(
        char if char.isascii() and char not in '"\\' else "_"
        for char in artifact.original_name
    ) or "submission.zip"
    response.headers["Content-Disposition"] = (
        f"attachment; filename=\"{ascii_name}\"; "
        f"filename*=UTF-8''{quote(artifact.original_name)}"
    )
    log_event("artifact_downloaded", artifact_id=str(artifact.id))
    return response


@bp.delete("/internal/artifacts/<artifact_id>")
def delete_artifact(artifact_id: str):
    repo = ArtifactRepository(g.db)
    artifact = repo.get(_parse_artifact_id(artifact_id))
    if artifact is None:
        return "", 204

    storage = current_app.extensions["storage"]
    try:
        storage.delete_object(artifact.s3_key)
    except ClientError as error:
        code = str(error.response.get("Error", {}).get("Code", ""))
        if code not in {"404", "NoSuchKey", "NotFound"}:
            log_event(
                "artifact_delete_failed",
                level=logging.ERROR,
                artifact_id=str(artifact.id),
                error_type=type(error).__name__,
            )
            raise storage_error() from error
    except BotoCoreError as error:
        log_event(
            "artifact_delete_failed",
            level=logging.ERROR,
            artifact_id=str(artifact.id),
            error_type=type(error).__name__,
        )
        raise storage_error() from error

    try:
        repo.delete(artifact)
    except SQLAlchemyError as error:
        g.db.rollback()
        log_event(
            "artifact_metadata_delete_failed",
            level=logging.ERROR,
            artifact_id=str(artifact.id),
            error_type=type(error).__name__,
        )
        raise AppError(
            "DATABASE_UNAVAILABLE",
            "Could not delete artifact metadata",
            503,
            service="file-service",
            retryable=True,
        ) from error

    log_event("artifact_deleted", artifact_id=str(artifact.id))
    return "", 204


health_bp = Blueprint("health", __name__)


@health_bp.get("/health")
def health():
    return jsonify({"status": "ok", "service": "file-service"})


@health_bp.get("/health/ready")
def health_ready():
    database = {"status": "up"}
    storage = {"status": "up"}
    try:
        g.db.execute(text("SELECT 1"))
    except Exception as error:
        database = {"status": "down", "error": type(error).__name__}
        g.db.rollback()
    try:
        current_app.extensions["storage"].head_bucket()
    except Exception as error:
        storage = {"status": "down", "error": type(error).__name__}

    ready = database["status"] == "up" and storage["status"] == "up"
    return (
        jsonify(
            {
                "status": "ready" if ready else "not_ready",
                "service": "file-service",
                "checks": {"database": database, "s3": storage},
            }
        ),
        200 if ready else 503,
    )
