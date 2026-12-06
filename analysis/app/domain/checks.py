"""Heuristic 'buildability' checks.

Template Method: BaseCheck.execute() owns error handling and delegates to _run().
All checks are blocking; there are no warnings at the check level.
"""
from __future__ import annotations

import io
import logging
import re
import zipfile
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import ClassVar

import yaml

from .policies import get_policy

logger = logging.getLogger("app")

COMPOSE_FILES = {
    "docker-compose.yml",
    "docker-compose.yaml",
    "compose.yml",
    "compose.yaml",
}
BINARY_EXTENSIONS = {
    ".exe",
    ".dll",
    ".so",
    ".dylib",
    ".class",
    ".jar",
    ".o",
    ".obj",
    ".a",
    ".pyc",
    ".pyo",
    ".pyd",
}
IGNORED_BINARY_DIRS = {"target", "vendor", ".git", "node_modules", "__pycache__"}
RUN_MARKERS = ("run.sh", *sorted(COMPOSE_FILES))
DOCKERFILE_MAX_BYTES = 2 * 1024 * 1024


class CheckFailure(Exception):
    """Raised by a check when the submission does not satisfy it."""


@dataclass(frozen=True)
class CheckResult:
    name: str
    status: str
    message: str

    @property
    def passed(self) -> bool:
        return self.status == "passed"

    def to_dict(self) -> dict[str, str]:
        return {"name": self.name, "status": self.status, "message": self.message}


@dataclass
class CheckContext:
    data: bytes
    filename: str = "submission.zip"
    language: str = "any"
    max_size_bytes: int = 10 * 1024 * 1024
    max_uncompressed_bytes: int = 100 * 1024 * 1024
    max_files: int = 1000
    max_compression_ratio: int = 100

    _zip: zipfile.ZipFile | None = field(default=None, init=False, repr=False)
    _zip_error: str | None = field(default=None, init=False, repr=False)
    _root_prefix: str | None = field(default=None, init=False, repr=False)
    _cached_names: list[str] | None = field(default=None, init=False, repr=False)

    def require_zip(self) -> zipfile.ZipFile:
        if self._zip is not None:
            return self._zip
        if self._zip_error:
            raise CheckFailure(self._zip_error)
        try:
            self._zip = zipfile.ZipFile(io.BytesIO(self.data))
        except zipfile.BadZipFile:
            self._zip_error = "Файл не является корректным ZIP-архивом"
            raise CheckFailure(self._zip_error)
        except Exception as error:  # noqa: BLE001 - malformed archives vary
            self._zip_error = f"Не удалось открыть ZIP-архив ({type(error).__name__})"
            logger.warning("zip_open_failed", extra={"fields": {"error_type": type(error).__name__}})
            raise CheckFailure(self._zip_error)
        return self._zip

    def entries(self) -> list[zipfile.ZipInfo]:
        return self.require_zip().infolist()

    @staticmethod
    def normalize(name: str) -> str:
        return name.replace("\\", "/")

    def root_prefix(self) -> str:
        if self._root_prefix is None:
            self._root_prefix = _detect_root_prefix(self.entries())
        return self._root_prefix

    def relative_names(self) -> list[str]:
        if self._cached_names is not None:
            return self._cached_names
        prefix = self.root_prefix()
        names: list[str] = []
        for info in self.entries():
            if info.is_dir():
                continue
            name = self.normalize(info.filename)
            if name.startswith("__MACOSX/"):
                continue
            if prefix:
                if not name.startswith(prefix):
                    continue
                relative = name[len(prefix) :]
            else:
                relative = name.lstrip("/")
            if relative:
                names.append(relative)
        self._cached_names = names
        return names

    def file_names(self) -> set[str]:
        return set(self.relative_names())

    def root_files(self) -> set[str]:
        return {name for name in self.relative_names() if "/" not in name}

    def read_root_file(self, filename: str, limit: int = DOCKERFILE_MAX_BYTES) -> bytes:
        prefix = self.root_prefix()
        for info in self.entries():
            if info.is_dir():
                continue
            name = self.normalize(info.filename)
            if prefix and name.startswith(prefix):
                relative = name[len(prefix) :]
            else:
                relative = name.lstrip("/")
            if relative != filename:
                continue
            if info.file_size > limit:
                raise CheckFailure(f"Файл {filename} слишком большой для проверки")
            with self.require_zip().open(info) as handle:
                data = handle.read(limit + 1)
            if len(data) > limit:
                raise CheckFailure(f"Файл {filename} слишком большой для проверки")
            return data
        raise CheckFailure(f"Файл {filename} не найден в корне проекта")

    def close(self) -> None:
        if self._zip is not None:
            self._zip.close()
            self._zip = None


def _detect_root_prefix(entries: list[zipfile.ZipInfo]) -> str:
    """Return 'project/' if every real file is inside a single top-level folder."""
    names: list[str] = []
    for info in entries:
        if info.is_dir():
            continue
        name = info.filename.replace("\\", "/")
        if not name or name.startswith("__MACOSX/"):
            continue
        if name.startswith(".git/") or name in {".DS_Store", "Thumbs.db"}:
            continue
        names.append(name)
    if not names:
        return ""
    top_level: set[str] = set()
    for name in names:
        if "/" not in name:
            return ""
        top_level.add(name.split("/", 1)[0])
    if len(top_level) != 1:
        return ""
    prefix = next(iter(top_level)) + "/"
    if all(name.startswith(prefix) for name in names):
        return prefix
    return ""


class BaseCheck(ABC):
    name: ClassVar[str]

    def execute(self, ctx: CheckContext) -> CheckResult:
        try:
            message = self._run(ctx)
            return CheckResult(self.name, "passed", message or "Проверка пройдена")
        except CheckFailure as error:
            return CheckResult(self.name, "failed", str(error))
        except Exception as error:  # noqa: BLE001 - a check must never kill analysis
            logger.warning(
                "check_crashed",
                extra={"fields": {"check": self.name, "error_type": type(error).__name__}},
            )
            return CheckResult(
                self.name,
                "failed",
                f"Внутренняя ошибка проверки ({type(error).__name__})",
            )

    @abstractmethod
    def _run(self, ctx: CheckContext) -> str:
        raise NotImplementedError


class FilePresentCheck(BaseCheck):
    name = "file_present"

    def _run(self, ctx: CheckContext) -> str:
        if not ctx.data:
            raise CheckFailure("Файл пустой (0 байт)")
        return f"Файл не пустой: {len(ctx.data)} байт"


class SizeLimitCheck(BaseCheck):
    name = "size_limit"

    def __init__(self, max_bytes: int) -> None:
        self.max_bytes = max_bytes

    def _run(self, ctx: CheckContext) -> str:
        if len(ctx.data) > self.max_bytes:
            raise CheckFailure(
                f"Размер файла {len(ctx.data)} байт превышает лимит {self.max_bytes} байт"
            )
        return f"Размер в пределах лимита: {len(ctx.data)} байт"


class ZipValidCheck(BaseCheck):
    name = "zip_valid"

    def _run(self, ctx: CheckContext) -> str:
        archive = ctx.require_zip()
        entries = archive.infolist()
        if not entries:
            raise CheckFailure("ZIP-архив пуст")
        encrypted = [info.filename for info in entries if info.flag_bits & 0x1]
        if encrypted:
            raise CheckFailure(f"Найдены зашифрованные файлы: {', '.join(encrypted[:3])}")
        return f"ZIP корректный, записей: {len(entries)}"


class SafeArchiveCheck(BaseCheck):
    name = "safe_archive"

    def _run(self, ctx: CheckContext) -> str:
        entries = ctx.entries()
        files = [info for info in entries if not info.is_dir()]
        if len(files) > ctx.max_files:
            raise CheckFailure(
                f"В архиве {len(files)} файлов, лимит {ctx.max_files}"
            )

        total_uncompressed = 0
        total_compressed = 0
        for info in entries:
            name = ctx.normalize(info.filename)
            if "\x00" in name:
                raise CheckFailure("Имя файла содержит NUL-байт")
            if name.startswith("/") or re.match(r"^[A-Za-z]:", name):
                raise CheckFailure(f"Абсолютный путь в архиве: {name}")
            parts = [part for part in name.split("/") if part]
            if any(part == ".." for part in parts):
                raise CheckFailure(f"Path traversal в архиве: {name}")
            mode = (info.external_attr >> 16) & 0o170000
            if mode == 0o120000:
                raise CheckFailure(f"Символическая ссылка в архиве: {name}")
            if not info.is_dir():
                total_uncompressed += info.file_size
                total_compressed += info.compress_size

        if total_uncompressed > ctx.max_uncompressed_bytes:
            raise CheckFailure(
                "Суммарный распакованный размер "
                f"{total_uncompressed} байт превышает лимит {ctx.max_uncompressed_bytes}"
            )
        if total_uncompressed > 0 and total_compressed == 0:
            raise CheckFailure("Подозрительное сжатие: распакованный размер без сжатых данных")
        if total_compressed and total_uncompressed / total_compressed > ctx.max_compression_ratio:
            raise CheckFailure(
                "Коэффициент сжатия "
                f"{total_uncompressed / total_compressed:.0f}:1 превышает "
                f"{ctx.max_compression_ratio}:1"
            )
        return (
            f"Архив безопасен: файлов {len(files)}, "
            f"распакованный размер {total_uncompressed} байт"
        )


class SourceFilesCheck(BaseCheck):
    name = "source_files"

    def __init__(self, policy) -> None:
        self.policy = policy

    def _run(self, ctx: CheckContext) -> str:
        passed, message = self.policy.evaluate(ctx)
        if not passed:
            raise CheckFailure(message)
        return message


class BuildMarkerCheck(BaseCheck):
    name = "build_marker"

    def _run(self, ctx: CheckContext) -> str:
        root = ctx.root_files()
        root_lower = {name.lower(): name for name in root}
        found = [
            root_lower[marker]
            for marker in (
                "cargo.toml",
                "go.mod",
                "requirements.txt",
                "pyproject.toml",
                "makefile",
            )
            if marker in root_lower
        ]
        dockerfiles = sorted(
            name for name in root if name.lower().startswith("dockerfile")
        )
        if dockerfiles:
            found.append(dockerfiles[0])
        if not found:
            raise CheckFailure(
                "Не найден Cargo.toml, go.mod, requirements.txt, pyproject.toml, "
                "Makefile или Dockerfile"
            )
        return f"Найдены маркеры сборки: {', '.join(sorted(found))}"


class RunMarkerCheck(BaseCheck):
    name = "run_marker"

    def __init__(self, language: str) -> None:
        self.language = language

    def _run(self, ctx: CheckContext) -> str:
        root = ctx.root_files()
        root_lower = {name.lower(): name for name in root}
        found = [name for name in RUN_MARKERS if name in root]
        if not found and self.language.lower() in {"cpp", "any"}:
            if "makefile" in root_lower:
                return "Makefile используется как точка сборки и запуска"
        if self.language.lower() == "any" and not found:
            if any(name.lower().startswith("dockerfile") for name in root):
                return "Docker-only проект: Dockerfile используется как точка запуска"
        if not found:
            raise CheckFailure("Не найден run.sh, compose-файл или Makefile")
        return f"Найдены маркеры запуска: {', '.join(found)}"


class ReadmePresentCheck(BaseCheck):
    name = "readme_present"

    def _run(self, ctx: CheckContext) -> str:
        readmes = sorted(
            name for name in ctx.root_files() if name.lower().startswith("readme")
        )
        if not readmes:
            raise CheckFailure("В корне проекта нет README")
        return f"README найден: {readmes[0]}"


class NoBinariesCheck(BaseCheck):
    name = "no_binaries"

    def _run(self, ctx: CheckContext) -> str:
        binaries: list[str] = []
        for name in ctx.relative_names():
            parts = name.split("/")
            directories = {part.lower() for part in parts[:-1]}
            if directories & IGNORED_BINARY_DIRS:
                continue
            lowered = name.lower()
            if any(lowered.endswith(extension) for extension in BINARY_EXTENSIONS):
                binaries.append(name)
        if binaries:
            preview = ", ".join(binaries[:5])
            suffix = "" if len(binaries) <= 5 else f" и ещё {len(binaries) - 5}"
            raise CheckFailure(f"Найдены бинарные файлы: {preview}{suffix}")
        return "Бинарные файлы не найдены"


class ComposeValidCheck(BaseCheck):
    name = "compose_valid"

    def _run(self, ctx: CheckContext) -> str:
        compose_files = sorted(
            name for name in ctx.root_files() if name.lower() in COMPOSE_FILES
        )
        if not compose_files:
            return "Compose-файл не найден, проверка не требуется"
        for filename in compose_files:
            data = ctx.read_root_file(filename)
            try:
                parsed = yaml.safe_load(data)
            except yaml.YAMLError as error:
                raise CheckFailure(f"{filename}: некорректный YAML ({error})")
            if not isinstance(parsed, dict):
                raise CheckFailure(f"{filename}: YAML не является объектом")
        return f"Compose-файлы валидны: {', '.join(compose_files)}"


def collect_found_build_files(ctx: CheckContext) -> list[str]:
    root = ctx.root_files()
    root_lower = {name.lower(): name for name in root}
    found: list[str] = []
    for marker in (
        "cargo.toml",
        "go.mod",
        "requirements.txt",
        "pyproject.toml",
        "makefile",
        "dockerfile",
        "run.sh",
    ):
        if marker in root_lower:
            found.append(root_lower[marker])
    for name in sorted(COMPOSE_FILES):
        if name in root:
            found.append(name)
    for name in sorted(root):
        if name.lower().startswith("dockerfile") and name not in found:
            found.append(name)
    return sorted(set(found))
