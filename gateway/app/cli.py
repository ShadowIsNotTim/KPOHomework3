"""Gateway CLI: schema bootstrap, bootstrap admin and demo seed."""
from __future__ import annotations

import logging
import sys

import click
from flask import current_app
from sqlalchemy import func, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import sessionmaker
from werkzeug.security import generate_password_hash

from common.db import init_schema
from common.logging_utils import log_event

from .domain import Role
from .models import Assignment, Base, Group, Submission, User

ADVISORY_LOCK_KEY = 732601


def _seed_data(session) -> dict[str, int]:
    group_a = Group(name="KPO-2026-1")
    group_b = Group(name="KPO-2026-2")
    session.add_all([group_a, group_b])
    session.flush()

    users_spec = [
        ("admin", "admin", Role.ADMIN, []),
        ("teacher", "teacher", Role.TEACHER, [group_a, group_b]),
        ("assistant1", "assistant1", Role.ASSISTANT, [group_a]),
        ("assistant2", "assistant2", Role.ASSISTANT, [group_b]),
        ("student1", "student1", Role.STUDENT, [group_a]),
        ("student2", "student2", Role.STUDENT, [group_a]),
        ("student3", "student3", Role.STUDENT, [group_b]),
    ]
    users: dict[str, User] = {}
    for login, password, role, groups in users_spec:
        user = User(
            login=login,
            password_hash=generate_password_hash(password),
            role=int(role),
            is_active=True,
        )
        user.groups.extend(groups)
        session.add(user)
        users[login] = user
    session.flush()

    assignments = [
        Assignment(
            title="ДЗ-1 Rust",
            description="Сдача проекта на Rust. Нужны Cargo.toml, run.sh или compose.",
            language="rust",
            created_by=users["teacher"].id,
            groups=[group_a, group_b],
        ),
        Assignment(
            title="ДЗ-2 Go",
            description="Сдача проекта на Go. Нужны go.mod, run.sh или compose.",
            language="go",
            created_by=users["teacher"].id,
            groups=[group_a],
        ),
        Assignment(
            title="ДЗ-3 Docker",
            description="Docker-проект: Dockerfile, README и корректный compose.",
            language="any",
            created_by=users["teacher"].id,
            groups=[group_b],
        ),
        Assignment(
            title="ДЗ-4 Python",
            description="Сдача проекта на Python 3. Нужны .py, requirements.txt или pyproject.toml.",
            language="python",
            created_by=users["teacher"].id,
            groups=[group_a, group_b],
        ),
        Assignment(
            title="ДЗ-5 C++",
            description="Сдача проекта на C++. Нужны исходники и Makefile.",
            language="cpp",
            created_by=users["teacher"].id,
            groups=[group_a],
        ),
    ]
    session.add_all(assignments)
    session.commit()
    return {
        "users": len(users_spec),
        "groups": 2,
        "assignments": len(assignments),
        "submissions": 0,
    }


def _empty_database(session) -> bool:
    counts = [
        session.execute(select(func.count(User.id))).scalar_one(),
        session.execute(select(func.count(Group.id))).scalar_one(),
        session.execute(select(func.count(Assignment.id))).scalar_one(),
        session.execute(select(func.count(Submission.id))).scalar_one(),
    ]
    return all(int(count) == 0 for count in counts)


def register_cli(app) -> None:
    @app.cli.command("db-init")
    def db_init() -> None:
        """Create gateway tables (idempotent)."""
        init_schema(app.extensions["engine"], Base.metadata)
        log_event("database_schema_ready")

    @app.cli.command("ensure-admin")
    def ensure_admin() -> None:
        """Create the initial admin from env if the users table is empty."""
        login = (current_app.config.get("BOOTSTRAP_ADMIN_LOGIN") or "").strip()
        password = current_app.config.get("BOOTSTRAP_ADMIN_PASSWORD") or ""
        session = current_app.extensions["session_factory"]()
        try:
            count = session.execute(select(func.count(User.id))).scalar_one()
            if int(count) > 0:
                log_event("bootstrap_admin_skipped", reason="users_not_empty")
                return
            if not login or not password:
                log_event(
                    "bootstrap_admin_skipped",
                    level=logging.WARNING,
                    reason="credentials_not_configured",
                )
                return
            session.add(
                User(
                    login=login.lower(),
                    password_hash=generate_password_hash(password),
                    role=int(Role.ADMIN),
                    is_active=True,
                )
            )
            session.commit()
            log_event("bootstrap_admin_created", login=login.lower())
        except SQLAlchemyError as error:
            session.rollback()
            log_event(
                "bootstrap_admin_failed",
                level=logging.ERROR,
                error_type=type(error).__name__,
            )
            raise SystemExit(1) from error
        finally:
            session.close()

    @app.cli.command("seed-demo")
    def seed_demo() -> None:
        """Fill an empty database with demo users/groups/assignments."""
        engine = app.extensions["engine"]
        connection = engine.connect()
        lock_acquired = False
        session = None
        try:
            if engine.dialect.name == "postgresql":
                connection.execute(text(f"SELECT pg_advisory_lock({ADVISORY_LOCK_KEY})"))
                connection.commit()
                lock_acquired = True
            session = sessionmaker(bind=connection, expire_on_commit=False)()
            if not _empty_database(session):
                log_event(
                    "demo_seed_skipped",
                    level=logging.WARNING,
                    reason="db_not_empty",
                )
                return
            counts = _seed_data(session)
            log_event("demo_seed_loaded", **counts)
        except Exception as error:  # noqa: BLE001
            if session is not None:
                session.rollback()
            log_event(
                "demo_seed_failed",
                level=logging.ERROR,
                error_type=type(error).__name__,
            )
            raise SystemExit(1) from error
        finally:
            if session is not None:
                session.close()
            if lock_acquired:
                try:
                    connection.execute(
                        text(f"SELECT pg_advisory_unlock({ADVISORY_LOCK_KEY})")
                    )
                    connection.commit()
                except Exception:
                    pass
            connection.close()
