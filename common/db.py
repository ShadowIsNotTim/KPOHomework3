"""Database helpers: engine creation, schema bootstrap, per-request session."""
from __future__ import annotations

import logging
import time

from sqlalchemy import create_engine
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from .logging_utils import log_event


def make_engine(database_url: str):
    kwargs: dict = {"pool_pre_ping": True, "future": True}
    if database_url.startswith("sqlite"):
        kwargs["connect_args"] = {"check_same_thread": False}
        if database_url in ("sqlite://", "sqlite:///:memory:"):
            kwargs["poolclass"] = StaticPool
    return create_engine(database_url, **kwargs)


def make_session_factory(engine):
    return sessionmaker(bind=engine, expire_on_commit=False, autoflush=False)


def init_schema(engine, metadata, attempts: int = 60, delay_seconds: float = 1.0) -> None:
    last_error: Exception | None = None
    for attempt in range(1, attempts + 1):
        try:
            metadata.create_all(engine)
            log_event("database_schema_ready", attempt=attempt)
            return
        except OperationalError as error:
            last_error = error
            log_event(
                "database_wait",
                level=logging.WARNING,
                attempt=attempt,
                error=type(error).__name__,
            )
            time.sleep(delay_seconds)
    if last_error is not None:
        raise last_error
    raise RuntimeError("database schema initialization failed")
