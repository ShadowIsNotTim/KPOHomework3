#!/usr/bin/env python3
"""Build ZIP fixtures for the demo upload script."""
from __future__ import annotations

import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
FIXTURES = ROOT / "fixtures"
OUTPUT = FIXTURES / "archives"

NAMES = [
    "valid_rust",
    "valid_go",
    "valid_python",
    "valid_cpp",
    "valid_docker",
    "invalid_no_readme",
    "invalid_binary",
    "invalid_no_run",
    "invalid_compose",
]


def build(name: str) -> Path:
    source = FIXTURES / name
    target = OUTPUT / f"{name}.zip"
    if not source.is_dir():
        raise SystemExit(f"fixture directory not found: {source}")
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as archive:
        for path in sorted(source.rglob("*")):
            if not path.is_file() or "__pycache__" in path.parts:
                continue
            archive.write(path, f"{name}/{path.relative_to(source).as_posix()}")
    return target


def main() -> int:
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for name in NAMES:
        path = build(name)
        print(f"{path.relative_to(ROOT)} ({path.stat().st_size} bytes)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
