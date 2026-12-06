"""Report repository (Analysis owns the only reports table)."""
from __future__ import annotations

import uuid
from typing import TYPE_CHECKING

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from common.timeutils import utcnow

from .models import Report

if TYPE_CHECKING:
    from .domain.report import BuildReport


def _as_uuid(value: str | uuid.UUID) -> uuid.UUID:
    return value if isinstance(value, uuid.UUID) else uuid.UUID(str(value))


class ReportRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, submission_id: str | uuid.UUID) -> Report | None:
        return self.session.execute(
            select(Report).where(Report.submission_id == _as_uuid(submission_id))
        ).scalar_one_or_none()

    def list_by_assignment(self, assignment_id: str | uuid.UUID) -> list[Report]:
        return list(
            self.session.execute(
                select(Report)
                .where(Report.assignment_id == _as_uuid(assignment_id))
                .order_by(Report.created_at.desc())
            ).scalars()
        )

    def upsert(self, report: "BuildReport") -> Report:
        row = self.get(report.submission_id)
        if row is None:
            row = Report(
                id=uuid.uuid4(),
                submission_id=_as_uuid(report.submission_id),
                assignment_id=_as_uuid(report.assignment_id),
                success=report.success,
                status=report.status,
                summary=report.summary,
                checks=[check.to_dict() for check in report.checks],
                found_build_files=list(report.found_build_files),
                profile=dict(report.profile),
                duration_ms=report.duration_ms,
                created_at=report.created_at,
            )
            self.session.add(row)
        else:
            row.assignment_id = _as_uuid(report.assignment_id)
            row.success = report.success
            row.status = report.status
            row.summary = report.summary
            row.checks = [check.to_dict() for check in report.checks]
            row.found_build_files = list(report.found_build_files)
            row.profile = dict(report.profile)
            row.duration_ms = report.duration_ms
            row.created_at = report.created_at

        try:
            self.session.commit()
        except IntegrityError:
            # Two analyses for the same submission raced. Keep one row.
            self.session.rollback()
            row = self.get(report.submission_id)
            if row is None:
                raise
            row.assignment_id = _as_uuid(report.assignment_id)
            row.success = report.success
            row.status = report.status
            row.summary = report.summary
            row.checks = [check.to_dict() for check in report.checks]
            row.found_build_files = list(report.found_build_files)
            row.profile = dict(report.profile)
            row.duration_ms = report.duration_ms
            row.created_at = utcnow()
            self.session.commit()
        return row
