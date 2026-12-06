"""AnalyzeSubmission use case."""
from __future__ import annotations

import logging
import time

from sqlalchemy.exc import SQLAlchemyError

from common.errors import AppError
from common.logging_utils import log_event

from ..domain.checks import CheckContext, collect_found_build_files
from ..domain.plan import CheckPlanBuilder
from ..domain.report import BuildReport
from ..repository import ReportRepository


class AnalyzeSubmission:
    def __init__(
        self,
        downloader,
        session_factory,
        max_upload_bytes: int,
        max_uncompressed_bytes: int,
        max_files: int,
        max_compression_ratio: int,
    ) -> None:
        self.downloader = downloader
        self.session_factory = session_factory
        self.max_upload_bytes = max_upload_bytes
        self.max_uncompressed_bytes = max_uncompressed_bytes
        self.max_files = max_files
        self.max_compression_ratio = max_compression_ratio

    def execute(
        self,
        submission_id: str,
        assignment_id: str,
        artifact_url: str,
        profile: dict,
        force: bool = False,
    ):
        session = self.session_factory()
        try:
            repository = ReportRepository(session)
            existing = repository.get(submission_id)
            if existing is not None and not force:
                log_event(
                    "analysis_cache_hit",
                    submission_id=submission_id,
                    assignment_id=assignment_id,
                )
                return existing.to_dict()

            started = time.perf_counter()
            log_event(
                "analysis_started",
                submission_id=submission_id,
                assignment_id=assignment_id,
                language=(profile or {}).get("language", "any"),
                force=force,
            )
            try:
                data = self.downloader.download(artifact_url)
            except AppError as error:
                log_event(
                    "analysis_download_failed",
                    submission_id=submission_id,
                    assignment_id=assignment_id,
                    error_code=error.code,
                    error_service=error.service,
                )
                raise

            language = str((profile or {}).get("language", "any"))
            context = CheckContext(
                data=data,
                language=language,
                max_size_bytes=self.max_upload_bytes,
                max_uncompressed_bytes=self.max_uncompressed_bytes,
                max_files=self.max_files,
                max_compression_ratio=self.max_compression_ratio,
            )
            try:
                checks = CheckPlanBuilder.for_profile(
                    profile, self.max_upload_bytes
                ).build()
                results = [check.execute(context) for check in checks]
                found_build_files = collect_found_build_files(context)
            finally:
                context.close()

            duration_ms = int((time.perf_counter() - started) * 1000)
            report = BuildReport.create(
                submission_id=submission_id,
                assignment_id=assignment_id,
                results=results,
                found_build_files=found_build_files,
                profile=profile or {},
                duration_ms=duration_ms,
            )
            row = repository.upsert(report)
            log_event(
                "analysis_completed",
                submission_id=submission_id,
                assignment_id=assignment_id,
                status=report.status,
                success=report.success,
                duration_ms=duration_ms,
                failed_checks=[
                    result.name for result in results if not result.passed
                ],
            )
            return row.to_dict()
        except SQLAlchemyError as error:
            session.rollback()
            log_event(
                "analysis_database_error",
                level=logging.ERROR,
                submission_id=submission_id,
                assignment_id=assignment_id,
                error_type=type(error).__name__,
            )
            raise AppError(
                "DATABASE_UNAVAILABLE",
                "Could not persist build report",
                503,
                service="analysis",
                retryable=True,
            ) from error
        finally:
            session.close()
