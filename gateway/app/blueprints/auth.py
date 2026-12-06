from __future__ import annotations

from flask import Blueprint, flash, g, jsonify, redirect, render_template, request, url_for

from common.errors import AppError

from ..dependencies import get_gateway_service
from ..security import (
    get_csrf_token,
    login_required,
    login_user,
    logout_user,
    safe_next,
)

bp = Blueprint("auth", __name__)


@bp.route("/login", methods=["GET", "POST"])
def login():
    if g.user is not None:
        return redirect(url_for("pages.assignments"))

    next_url = request.values.get("next")
    if request.method == "POST":
        login_value = request.form.get("login", "").strip()
        password = request.form.get("password", "")
        try:
            user = get_gateway_service().authenticate(login_value, password)
        except AppError as error:
            flash(error.message, "error")
            return render_template("login.html", login=login_value, next=next_url)
        login_user(user)
        return redirect(safe_next(next_url, url_for("pages.assignments")))

    return render_template("login.html", login="", next=next_url)


@bp.post("/logout")
@login_required
def logout():
    logout_user()
    flash("Вы вышли из системы.", "success")
    return redirect(url_for("auth.login"))


@bp.post("/api/auth/login")
def api_login():
    payload = request.get_json(silent=True)
    if payload is None:
        payload = request.form.to_dict()
    if not isinstance(payload, dict):
        raise AppError(
            "VALIDATION_ERROR", "JSON object expected", 400, service="gateway"
        )
    user = get_gateway_service().authenticate(
        str(payload.get("login", "")), str(payload.get("password", ""))
    )
    login_user(user)
    return jsonify({"user": user.to_dict(), "csrf_token": get_csrf_token()})


@bp.get("/api/me")
@login_required
def api_me():
    return jsonify({"user": g.user.to_dict()})


@bp.post("/api/auth/logout")
@login_required
def api_logout():
    logout_user()
    return jsonify({"status": "ok"})
