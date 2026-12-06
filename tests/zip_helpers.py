from __future__ import annotations

import io
import zipfile

RUST_FILES = {
    "Cargo.toml": b'[package]\nname = "demo"\nversion = "0.1.0"\n',
    "src/main.rs": b"fn main() { println!(\"hello\"); }\n",
    "run.sh": b"#!/bin/sh\ncargo run\n",
    "README.md": b"# Demo\n",
}

GO_FILES = {
    "go.mod": b"module demo\n\ngo 1.22\n",
    "main.go": b"package main\n\nfunc main() {}\n",
    "run.sh": b"#!/bin/sh\ngo run .\n",
    "README.md": b"# Demo\n",
}

PYTHON_FILES = {
    "main.py": b"def main():\n    print('hello')\n\nif __name__ == '__main__':\n    main()\n",
    "requirements.txt": b"# no dependencies\n",
    "run.sh": b"#!/bin/sh\npython3 main.py\n",
    "README.md": b"# Python demo\n",
}

CPP_FILES = {
    "main.cpp": b"#include <iostream>\nint main() { return 0; }\n",
    "Makefile": b"app: main.cpp\n\tg++ -o app main.cpp\n",
    "README.md": b"# C++ demo\n",
}

DOCKER_FILES = {
    "Dockerfile": b"FROM alpine:3.20\nCMD [\"true\"]\n",
    "README.md": b"# Docker demo\n",
}


def make_zip(
    files: dict[str, bytes],
    prefix: str | None = None,
    compression: int = zipfile.ZIP_DEFLATED,
) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", compression) as archive:
        for name, data in files.items():
            archive.writestr(f"{prefix}/{name}" if prefix else name, data)
    return buffer.getvalue()


def make_zip_entries(entries: list[tuple[str, bytes, int]]) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for name, data, external_attr in entries:
            info = zipfile.ZipInfo(name)
            info.external_attr = external_attr
            archive.writestr(info, data)
    return buffer.getvalue()
