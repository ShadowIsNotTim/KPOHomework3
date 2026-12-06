"""One-shot bucket bootstrap used by the s3-init compose service."""
from __future__ import annotations

import logging
import os
import sys
import time

from common.logging_utils import configure_logging, log_event

from .config import load_config
from .storage import S3Storage


def main() -> int:
    config = load_config()
    configure_logging("s3-init", config["LOG_LEVEL"])
    storage = S3Storage(
        endpoint=config["S3_ENDPOINT"],
        bucket=config["S3_BUCKET"],
        access_key=config["S3_ACCESS_KEY"],
        secret_key=config["S3_SECRET_KEY"],
        region=config["S3_REGION"],
    )
    attempts = int(os.getenv("S3_INIT_ATTEMPTS", "60"))
    for attempt in range(1, attempts + 1):
        try:
            created = storage.create_bucket_if_missing()
            log_event(
                "s3_bucket_ready",
                bucket=config["S3_BUCKET"],
                created=created,
                attempt=attempt,
            )
            return 0
        except Exception as error:  # noqa: BLE001 - S3 may be starting
            log_event(
                "s3_wait",
                level=logging.WARNING,
                attempt=attempt,
                error_type=type(error).__name__,
            )
            time.sleep(2)
    log_event(
        "s3_bucket_init_failed",
        level=logging.ERROR,
        bucket=config["S3_BUCKET"],
        attempts=attempts,
    )
    return 1


if __name__ == "__main__":
    sys.exit(main())
