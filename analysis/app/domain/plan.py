"""Builder for the ordered check plan (Builder pattern)."""
from __future__ import annotations

from .checks import (
    BaseCheck,
    BuildMarkerCheck,
    ComposeValidCheck,
    FilePresentCheck,
    NoBinariesCheck,
    ReadmePresentCheck,
    RunMarkerCheck,
    SafeArchiveCheck,
    SizeLimitCheck,
    SourceFilesCheck,
    ZipValidCheck,
)
from .policies import get_policy


class CheckPlanBuilder:
    def __init__(self) -> None:
        self._language = "any"
        self._max_upload_bytes = 10 * 1024 * 1024
        self._checks: list[BaseCheck] = []

    def for_language(self, language: str) -> "CheckPlanBuilder":
        self._language = (language or "any").lower()
        return self

    def with_upload_limit(self, max_upload_bytes: int) -> "CheckPlanBuilder":
        self._max_upload_bytes = max_upload_bytes
        return self

    def with_standard_checks(self) -> "CheckPlanBuilder":
        policy = get_policy(self._language)
        self._checks = [
            FilePresentCheck(),
            SizeLimitCheck(self._max_upload_bytes),
            ZipValidCheck(),
            SafeArchiveCheck(),
            SourceFilesCheck(policy),
            BuildMarkerCheck(),
            RunMarkerCheck(self._language),
            ReadmePresentCheck(),
            NoBinariesCheck(),
            ComposeValidCheck(),
        ]
        return self

    def build(self) -> list[BaseCheck]:
        if not self._checks:
            raise ValueError("No checks configured")
        return list(self._checks)

    @classmethod
    def for_profile(cls, profile: dict, max_upload_bytes: int) -> "CheckPlanBuilder":
        language = str((profile or {}).get("language", "any"))
        if language not in {"rust", "go", "python", "cpp", "any"}:
            language = "any"
        return (
            cls()
            .for_language(language)
            .with_upload_limit(max_upload_bytes)
            .with_standard_checks()
        )
