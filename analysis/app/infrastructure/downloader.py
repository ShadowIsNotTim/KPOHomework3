"""Artifact URL downloader (presigned S3 URL, no S3 credentials here)."""
from __future__ import annotations

import time

import requests

from common.errors import AppError
from common.logging_utils import log_event


class ArtifactDownloader:
    def __init__(
        self,
        max_bytes: int,
        connect_timeout: int = 5,
        read_timeout: int = 30,
    ) -> None:
        self.max_bytes = max_bytes
        self.timeout = (connect_timeout, read_timeout)

    def download(self, url: str) -> bytes:
        started = time.perf_counter()
        try:
            with requests.get(url, stream=True, timeout=self.timeout) as response:
                if response.status_code in (400, 401, 403):
                    raise AppError(
                        "ARTIFACT_URL_EXPIRED",
                        "Presigned artifact URL is expired or invalid",
                        410,
                        service="analysis",
                        retryable=True,
                    )
                if response.status_code != 200:
                    raise AppError(
                        "ARTIFACT_DOWNLOAD_FAILED",
                        f"Artifact storage returned HTTP {response.status_code}",
                        502,
                        service="analysis",
                        retryable=True,
                    )
                declared = response.headers.get("Content-Length")
                if declared and declared.isdigit() and int(declared) > self.max_bytes:
                    raise AppError(
                        "ARTIFACT_TOO_LARGE",
                        "Artifact exceeds the analysis download limit",
                        413,
                        service="analysis",
                        retryable=False,
                    )
                chunks: list[bytes] = []
                total = 0
                for chunk in response.iter_content(chunk_size=64 * 1024):
                    if not chunk:
                        continue
                    total += len(chunk)
                    if total > self.max_bytes:
                        raise AppError(
                            "ARTIFACT_TOO_LARGE",
                            "Artifact exceeds the analysis download limit",
                            413,
                            service="analysis",
                            retryable=False,
                        )
                    chunks.append(chunk)
        except requests.Timeout as error:
            log_event(
                "artifact_download_timeout",
                duration_ms=round((time.perf_counter() - started) * 1000, 2),
            )
            raise AppError(
                "ARTIFACT_DOWNLOAD_TIMEOUT",
                "Timed out while downloading artifact",
                504,
                service="analysis",
                retryable=True,
            ) from error
        except requests.RequestException as error:
            raise AppError(
                "ARTIFACT_DOWNLOAD_FAILED",
                "Could not download artifact",
                502,
                service="analysis",
                retryable=True,
            ) from error

        log_event(
            "artifact_downloaded",
            size_bytes=total,
            duration_ms=round((time.perf_counter() - started) * 1000, 2),
        )
        return b"".join(chunks)
