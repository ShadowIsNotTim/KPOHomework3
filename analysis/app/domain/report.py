"""Build report value object."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime

from common.timeutils import isoformat, utcnow

from .checks import CheckResult


@dataclass
class BuildReport:
    submission_id: str
    assignment_id: str
    success: bool
    status: str
    summary: str
    checks: list[CheckResult]
    found_build_files: list[str]
    profile: dict
    duration_ms: int
    created_at: datetime = field(default_factory=utcnow)

    @classmethod
    def create(
        cls,
        submission_id: str,
        assignment_id: str,
        results: list[CheckResult],
        found_build_files: list[str],
        profile: dict,
        duration_ms: int,
    ) -> "BuildReport":
        failed = [result for result in results if not result.passed]
        success = not failed
        if success:
            summary = (
                f"Все проверки пройдены ({len(results)}/{len(results)}). "
                "Проект выглядит собираемым."
            )
        else:
            names = ", ".join(result.name for result in failed)
            summary = f"Провалено {len(failed)} из {len(results)} проверок: {names}."
        return cls(
            submission_id=submission_id,
            assignment_id=assignment_id,
            success=success,
            status="passed" if success else "failed",
            summary=summary,
            checks=results,
            found_build_files=found_build_files,
            profile=profile,
            duration_ms=duration_ms,
        )

    def to_dict(self) -> dict:
        return {
            "submission_id": self.submission_id,
            "assignment_id": self.assignment_id,
            "success": self.success,
            "status": self.status,
            "summary": self.summary,
            "checks": [check.to_dict() for check in self.checks],
            "found_build_files": self.found_build_files,
            "created_at": isoformat(self.created_at),
        }
