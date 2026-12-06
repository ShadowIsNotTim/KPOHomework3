"""Language strategies for the Analysis service."""
from __future__ import annotations

from abc import ABC, abstractmethod
from typing import TYPE_CHECKING, ClassVar

if TYPE_CHECKING:
    from .checks import CheckContext


class LanguagePolicy(ABC):
    language: ClassVar[str]

    @abstractmethod
    def evaluate(self, ctx: "CheckContext") -> tuple[bool, str]:
        """Return (passed, human readable explanation)."""

    def docker_only_allowed(self) -> bool:
        return False


def _root_lower(ctx: "CheckContext") -> set[str]:
    return {name.lower() for name in ctx.root_files()}


class RustPolicy(LanguagePolicy):
    language = "rust"

    def evaluate(self, ctx: "CheckContext") -> tuple[bool, str]:
        rust_files = sorted(
            name for name in ctx.file_names() if name.lower().endswith(".rs")
        )
        if not rust_files:
            return False, "Не найдены исходники Rust (*.rs)"
        if "cargo.toml" not in _root_lower(ctx):
            return False, "Не найден Cargo.toml в корне проекта"
        return True, f"Rust-проект: {len(rust_files)} файл(ов) .rs, Cargo.toml"


class GoPolicy(LanguagePolicy):
    language = "go"

    def evaluate(self, ctx: "CheckContext") -> tuple[bool, str]:
        go_files = sorted(
            name for name in ctx.file_names() if name.lower().endswith(".go")
        )
        if not go_files:
            return False, "Не найдены исходники Go (*.go)"
        if "go.mod" not in _root_lower(ctx):
            return False, "Не найден go.mod в корне проекта"
        return True, f"Go-проект: {len(go_files)} файл(ов) .go, go.mod"


class PythonPolicy(LanguagePolicy):
    language = "python"

    def evaluate(self, ctx: "CheckContext") -> tuple[bool, str]:
        py_files = sorted(
            name for name in ctx.file_names() if name.lower().endswith(".py")
        )
        if not py_files:
            return False, "Не найдены исходники Python (*.py)"
        root = _root_lower(ctx)
        if "requirements.txt" not in root and "pyproject.toml" not in root:
            return False, "Не найден requirements.txt или pyproject.toml в корне проекта"
        return True, f"Python-проект: {len(py_files)} файл(ов) .py, зависимости"


class CppPolicy(LanguagePolicy):
    language = "cpp"
    SOURCE_EXTENSIONS = (".cpp", ".cc", ".cxx", ".c++")

    def evaluate(self, ctx: "CheckContext") -> tuple[bool, str]:
        cpp_files = sorted(
            name
            for name in ctx.file_names()
            if name.lower().endswith(self.SOURCE_EXTENSIONS)
        )
        if not cpp_files:
            return False, "Не найдены исходники C++ (*.cpp, *.cc, *.cxx)"
        if "makefile" not in _root_lower(ctx):
            return False, "Не найден Makefile в корне проекта"
        return True, f"C++-проект: {len(cpp_files)} файл(ов) исходников, Makefile"


class AnyPolicy(LanguagePolicy):
    language = "any"

    def evaluate(self, ctx: "CheckContext") -> tuple[bool, str]:
        for policy in (RustPolicy(), GoPolicy(), PythonPolicy(), CppPolicy()):
            passed, message = policy.evaluate(ctx)
            if passed:
                return True, message
        if any(name.lower().startswith("dockerfile") for name in ctx.root_files()):
            return True, "Docker-only проект: найден Dockerfile"
        return False, "Не найден Rust/Go/Python/C++ проект или Dockerfile"

    def docker_only_allowed(self) -> bool:
        return True


_POLICIES: dict[str, LanguagePolicy] = {
    "rust": RustPolicy(),
    "go": GoPolicy(),
    "python": PythonPolicy(),
    "cpp": CppPolicy(),
    "any": AnyPolicy(),
}


def get_policy(language: str | None) -> LanguagePolicy:
    return _POLICIES.get((language or "any").lower(), _POLICIES["any"])
