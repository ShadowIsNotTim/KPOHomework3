from __future__ import annotations

import zipfile

from analysis.app.domain.checks import CheckContext, collect_found_build_files
from analysis.app.domain.plan import CheckPlanBuilder
from tests.zip_helpers import (
    CPP_FILES,
    DOCKER_FILES,
    GO_FILES,
    PYTHON_FILES,
    RUST_FILES,
    make_zip,
    make_zip_entries,
)

MAX = 10 * 1024 * 1024


def run_checks(data: bytes, language: str = "rust", **context_kwargs):
    context = CheckContext(data=data, language=language, max_size_bytes=MAX, **context_kwargs)
    try:
        checks = CheckPlanBuilder.for_profile(
            {"language": language}, MAX
        ).build()
        return {check.name: check.execute(context) for check in checks}
    finally:
        context.close()


def test_valid_rust_project_passes_all_checks():
    results = run_checks(make_zip(RUST_FILES, prefix="project"), "rust")
    assert all(result.passed for result in results.values()), [
        (name, result.message) for name, result in results.items() if not result.passed
    ]


def test_valid_go_project_passes_all_checks():
    results = run_checks(make_zip(GO_FILES, prefix="demo"), "go")
    assert all(result.passed for result in results.values())


def test_valid_python_project_passes_all_checks():
    results = run_checks(make_zip(PYTHON_FILES, prefix="project"), "python")
    assert all(result.passed for result in results.values()), [
        (name, result.message) for name, result in results.items() if not result.passed
    ]


def test_valid_cpp_project_with_makefile_passes_all_checks():
    results = run_checks(make_zip(CPP_FILES, prefix="project"), "cpp")
    assert all(result.passed for result in results.values()), [
        (name, result.message) for name, result in results.items() if not result.passed
    ]


def test_python_requires_dependency_marker():
    files = dict(PYTHON_FILES)
    files.pop("requirements.txt")
    results = run_checks(make_zip(files), "python")
    assert results["source_files"].status == "failed"
    assert "requirements.txt" in results["source_files"].message


def test_cpp_requires_makefile():
    files = dict(CPP_FILES)
    files.pop("Makefile")
    results = run_checks(make_zip(files), "cpp")
    assert results["source_files"].status == "failed"
    assert "Makefile" in results["source_files"].message
    assert results["build_marker"].status == "failed"


def test_docker_only_project_passes_for_any_language():
    results = run_checks(make_zip(DOCKER_FILES, prefix="project"), "any")
    assert results["source_files"].passed
    assert results["run_marker"].passed
    assert results["build_marker"].passed


def test_readme_is_required_and_root_prefix_is_normalized():
    data = make_zip({key: value for key, value in RUST_FILES.items() if key != "README.md"}, prefix="project")
    results = run_checks(data, "rust")
    assert results["readme_present"].status == "failed"
    assert "README" in results["readme_present"].message


def test_readme_must_be_in_root_not_nested():
    files = dict(RUST_FILES)
    files.pop("README.md")
    files["docs/README.md"] = b"# nested\n"
    results = run_checks(make_zip(files, prefix="project"), "rust")
    assert results["readme_present"].status == "failed"


def test_binary_file_fails_but_ignored_directories_do_not():
    files = dict(RUST_FILES)
    files["target/debug/app.exe"] = b"MZ"
    results = run_checks(make_zip(files), "rust")
    assert results["no_binaries"].passed

    files["app.exe"] = b"MZ"
    results = run_checks(make_zip(files), "rust")
    assert results["no_binaries"].status == "failed"


def test_traversal_is_rejected():
    entries = [
        ("Cargo.toml", RUST_FILES["Cargo.toml"], 0),
        ("src/main.rs", RUST_FILES["src/main.rs"], 0),
        ("README.md", RUST_FILES["README.md"], 0),
        ("run.sh", RUST_FILES["run.sh"], 0),
        ("../evil.txt", b"x", 0),
    ]
    results = run_checks(make_zip_entries(entries), "rust")
    assert results["safe_archive"].status == "failed"
    assert "traversal" in results["safe_archive"].message.lower()


def test_absolute_path_is_rejected():
    entries = [
        ("Cargo.toml", RUST_FILES["Cargo.toml"], 0),
        ("/etc/passwd", b"x", 0),
    ]
    results = run_checks(make_zip_entries(entries), "rust")
    assert results["safe_archive"].status == "failed"


def test_symlink_is_rejected():
    entries = [
        ("Cargo.toml", RUST_FILES["Cargo.toml"], 0),
        ("src/main.rs", RUST_FILES["src/main.rs"], 0),
        ("README.md", RUST_FILES["README.md"], 0),
        ("run.sh", RUST_FILES["run.sh"], 0),
        ("link", b"target", (0o120777 << 16)),
    ]
    results = run_checks(make_zip_entries(entries), "rust")
    assert results["safe_archive"].status == "failed"


def test_compression_bomb_is_rejected():
    files = dict(RUST_FILES)
    files["huge.txt"] = b"\0" * (3 * 1024 * 1024)
    results = run_checks(make_zip(files), "rust")
    assert results["safe_archive"].status == "failed"
    assert "сжат" in results["safe_archive"].message.lower()


def test_invalid_zip_fails_dependent_checks():
    results = run_checks(b"not a zip", "rust")
    assert results["zip_valid"].status == "failed"
    assert results["safe_archive"].status == "failed"
    assert results["source_files"].status == "failed"


def test_rust_policy_requires_manifest_and_sources():
    files = dict(RUST_FILES)
    files.pop("Cargo.toml")
    results = run_checks(make_zip(files), "rust")
    assert results["source_files"].status == "failed"

    files = dict(RUST_FILES)
    files.pop("src/main.rs")
    results = run_checks(make_zip(files), "rust")
    assert results["source_files"].status == "failed"


def test_compose_yaml_is_validated():
    files = dict(RUST_FILES)
    files["compose.yml"] = b"services:\n  app:\n    image: demo\n"
    results = run_checks(make_zip(files), "rust")
    assert results["compose_valid"].passed

    files["compose.yml"] = b"services: [unclosed\n"
    results = run_checks(make_zip(files), "rust")
    assert results["compose_valid"].status == "failed"


def test_found_build_files_are_collected():
    data = make_zip(RUST_FILES, prefix="project")
    context = CheckContext(data=data, language="rust")
    try:
        context.require_zip()
        found = collect_found_build_files(context)
        assert "Cargo.toml" in found
        assert "run.sh" in found
    finally:
        context.close()


def test_zip_without_entries_is_invalid():
    buffer = __import__("io").BytesIO()
    with zipfile.ZipFile(buffer, "w"):
        pass
    results = run_checks(buffer.getvalue(), "rust")
    assert results["zip_valid"].status == "failed"
