"""Gateway domain: roles and authorization rules.

ORM models live in models.py; these functions only use entity attributes.
"""
from __future__ import annotations

from enum import IntEnum


class Role(IntEnum):
    STUDENT = 10
    ASSISTANT = 20
    TEACHER = 30
    ADMIN = 100

    @property
    def label(self) -> str:
        return {
            Role.STUDENT: "студент",
            Role.ASSISTANT: "ассистент",
            Role.TEACHER: "преподаватель",
            Role.ADMIN: "администратор",
        }[self]

    @classmethod
    def from_value(cls, value: int) -> "Role":
        try:
            return cls(int(value))
        except (ValueError, TypeError):
            return cls.STUDENT


STAFF_ROLES = {Role.ASSISTANT, Role.TEACHER}


def _group_ids(groups) -> set:
    return {group.id for group in groups}


def can_view_assignment(user, assignment) -> bool:
    if user.role == Role.ADMIN or assignment.created_by == user.id:
        return True
    if user.role == Role.STUDENT:
        return bool(_group_ids(user.groups) & _group_ids(assignment.groups))
    return user.role in STAFF_ROLES


def can_view_summary(user, assignment) -> bool:
    if user.role == Role.ADMIN or assignment.created_by == user.id:
        return True
    if user.role in STAFF_ROLES:
        return bool(_group_ids(user.groups) & _group_ids(assignment.groups))
    return False


def can_view_submission(user, submission) -> bool:
    assignment = submission.assignment
    if (
        user.role == Role.ADMIN
        or submission.user_id == user.id
        or assignment.created_by == user.id
    ):
        return True
    if user.role in STAFF_ROLES:
        viewer_groups = _group_ids(user.groups)
        return bool(viewer_groups & _group_ids(assignment.groups)) and bool(
            viewer_groups & _group_ids(submission.author.groups)
        )
    return False


def can_submit(user, assignment) -> bool:
    return user.role == Role.STUDENT and can_view_assignment(user, assignment)


def can_manage_users(user) -> bool:
    return user.role == Role.ADMIN


def can_manage_assignments(user) -> bool:
    return user.role in {Role.TEACHER, Role.ADMIN}
