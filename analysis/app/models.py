"""SQLAlchemy model owned by the Analysis service."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import JSON, Boolean, DateTime, Integer, String, Text, Uuid
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column

from common.timeutils import isoformat, utcnow


class Base(DeclarativeBase):
    pass


class Report(Base):
    __tablename__ = "reports"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    submission_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, unique=True, nullable=False, index=True
    )
    assignment_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False, index=True)
    success: Mapped[bool] = mapped_column(Boolean, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    summary: Mapped[str] = mapped_column(Text, nullable=False)
    checks: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    found_build_files: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    profile: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict)
    duration_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "submission_id": str(self.submission_id),
            "assignment_id": str(self.assignment_id),
            "success": self.success,
            "status": self.status,
            "summary": self.summary,
            "checks": self.checks or [],
            "found_build_files": self.found_build_files or [],
            "created_at": isoformat(self.created_at),
        }
