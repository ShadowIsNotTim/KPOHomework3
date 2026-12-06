from __future__ import annotations

from flask import Blueprint, flash, g, redirect, render_template, request, url_for

from common.errors import AppError

from ..dependencies import get_gateway_service
from ..domain import Role
from ..security import admin_required, teacher_or_admin_required

bp = Blueprint("admin", __name__)


def _redirect_users():
    return redirect(url_for("admin.users"))


@bp.get("/admin/users")
@admin_required
def users():
    data = get_gateway_service().list_admin_data()
    return render_template("admin_users.html", **data, roles=list(Role))


@bp.post("/admin/users")
@admin_required
def create_user():
    try:
        get_gateway_service().create_user(
            g.user,
            login=request.form.get("login", ""),
            password=request.form.get("password", ""),
            role=request.form.get("role", ""),
            group_ids=request.form.getlist("group_ids"),
        )
        flash("Пользователь создан.", "success")
    except AppError as error:
        flash(error.message, "error")
    return _redirect_users()


@bp.get("/admin/groups")
@admin_required
def groups():
    data = get_gateway_service().list_admin_data()
    return render_template("admin_groups.html", **data)


@bp.post("/admin/groups")
@admin_required
def create_group():
    try:
        get_gateway_service().create_group(g.user, request.form.get("name", ""))
        flash("Группа создана.", "success")
    except AppError as error:
        flash(error.message, "error")
    return redirect(url_for("admin.groups"))


@bp.get("/admin/assignments")
@teacher_or_admin_required
def assignments():
    data = get_gateway_service().list_admin_data()
    return render_template("admin_assignments.html", **data)


@bp.post("/admin/assignments")
@teacher_or_admin_required
def create_assignment():
    try:
        get_gateway_service().create_assignment(
            g.user,
            title=request.form.get("title", ""),
            description=request.form.get("description", ""),
            language=request.form.get("language", "any"),
            group_ids=request.form.getlist("group_ids"),
        )
        flash("Задание создано.", "success")
    except AppError as error:
        flash(error.message, "error")
    return redirect(url_for("admin.assignments"))
