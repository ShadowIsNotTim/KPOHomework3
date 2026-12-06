"""Session authentication, CSRF and role decorators."""
from __future__ import annotations

import secrets
import uuid
from functools import wraps

from flask import g, redirect, request, session, url_for

from common.errors import AppError

from .domain import Role
from .repository import UserRepository


def get_csrf_token() -> str:
    token = session.get("csrf_token")
    if not token:
        token = secrets.token_urlsafe(32)
        session["csrf_token"] = token
    return token


def login_user(user) -> None:
    session.clear()
    session["user_id"] = str(user.id)
    session["csrf_token"] = secrets.token_urlsafe(32)
    session.permanent = True


def logout_user() -> None:
    session.clear()


def safe_next(value: str | None, fallback: str) -> str:
    if value and value.startswith("/") and not value.startswith("//"):
        return value
    return fallback


def install_security(app) -> None:
    @app.before_request
    def _load_user():
        g.user = None
        # Static assets and health must stay reachable even when the DB is down.
        if request.path.startswith("/static/"):
            return None
        if request.path.startswith("/health") or request.path == "/api/health":
            return None
        raw_user_id = session.get("user_id")
        if not raw_user_id:
            return None
        try:
            user_id = uuid.UUID(raw_user_id)
        except ValueError:
            session.clear()
            return None
        user = UserRepository(g.db).get(user_id)
        if user is None or not user.is_active:
            session.clear()
            return None
        g.user = user
        return None

    @app.before_request
    def _csrf_protect():
        if request.method in {"GET", "HEAD", "OPTIONS", "TRACE"}:
            return None
        if request.path in {"/login", "/api/auth/login"}:
            return None
        expected = session.get("csrf_token")
        supplied = request.headers.get("X-CSRF-Token") or request.form.get(
            "csrf_token"
        )
        if (
            not expected
            or not supplied
            or not secrets.compare_digest(str(expected), str(supplied))
        ):
            raise AppError(
                "CSRF_INVALID",
                "CSRF-токен отсутствует или неверен",
                400,
                service="gateway",
            )
        return None


def login_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if getattr(g, "user", None) is None:
            if request.path.startswith("/api/"):
                raise AppError(
                    "AUTH_REQUIRED",
                    "Требуется авторизация",
                    401,
                    service="gateway",
                )
            return redirect(
                url_for("auth.login", next=request.full_path.rstrip("?"))
            )
        return view(*args, **kwargs)

    return wrapped


def roles_required(*roles: Role):
    allowed = set(roles)

    def decorator(view):
        @wraps(view)
        def wrapped(*args, **kwargs):
            if getattr(g, "user", None) is None:
                if request.path.startswith("/api/"):
                    raise AppError(
                        "AUTH_REQUIRED",
                        "Требуется авторизация",
                        401,
                        service="gateway",
                    )
                return redirect(
                    url_for("auth.login", next=request.full_path.rstrip("?"))
                )
            if g.user.role_enum not in allowed:
                raise AppError(
                    "ACCESS_DENIED",
                    "Недостаточно прав",
                    403,
                    service="gateway",
                )
            return view(*args, **kwargs)

        return wrapped

    return decorator


def admin_required(view):
    return roles_required(Role.ADMIN)(view)


def teacher_or_admin_required(view):
    return roles_required(Role.TEACHER, Role.ADMIN)(view)
