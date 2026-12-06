"""Repositories for the Gateway's own database."""
from __future__ import annotations

import uuid

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from .domain import Role
from .models import Assignment, Group, Submission, User, assignment_groups


class UserRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, user_id: uuid.UUID) -> User | None:
        return self.session.get(User, user_id)

    def get_by_login(self, login: str) -> User | None:
        normalized = login.strip().lower()
        return self.session.execute(
            select(User).where(func.lower(User.login) == normalized)
        ).scalar_one_or_none()

    def list_all(self) -> list[User]:
        return list(self.session.execute(select(User).order_by(User.login)).scalars())

    def create(self, login: str, password_hash: str, role: Role) -> User:
        user = User(
            login=login.strip().lower(),
            password_hash=password_hash,
            role=int(role),
            is_active=True,
        )
        self.session.add(user)
        self.session.commit()
        return user

    def add_to_groups(self, user: User, groups: list[Group]) -> None:
        existing = {group.id for group in user.groups}
        for group in groups:
            if group.id not in existing:
                user.groups.append(group)
        self.session.commit()

    def set_groups(self, user: User, groups: list[Group]) -> None:
        user.groups = list(groups)
        self.session.commit()

    def count(self) -> int:
        return int(self.session.execute(select(func.count(User.id))).scalar_one())


class GroupRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, group_id: uuid.UUID) -> Group | None:
        return self.session.get(Group, group_id)

    def get_many(self, ids: list[uuid.UUID]) -> list[Group]:
        if not ids:
            return []
        return list(
            self.session.execute(select(Group).where(Group.id.in_(ids))).scalars()
        )

    def list_all(self) -> list[Group]:
        return list(self.session.execute(select(Group).order_by(Group.name)).scalars())

    def get_by_name(self, name: str) -> Group | None:
        return self.session.execute(
            select(Group).where(func.lower(Group.name) == name.strip().lower())
        ).scalar_one_or_none()

    def create(self, name: str) -> Group:
        group = Group(name=name.strip())
        self.session.add(group)
        self.session.commit()
        return group

    def count(self) -> int:
        return int(self.session.execute(select(func.count(Group.id))).scalar_one())


class AssignmentRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def get(self, assignment_id: uuid.UUID) -> Assignment | None:
        return self.session.get(Assignment, assignment_id)

    def list_visible_for(self, user: User) -> list[Assignment]:
        statement = select(Assignment).order_by(Assignment.created_at.desc())
        if user.role_enum == Role.STUDENT:
            group_ids = [group.id for group in user.groups]
            if not group_ids:
                return []
            statement = (
                statement.join(
                    assignment_groups,
                    assignment_groups.c.assignment_id == Assignment.id,
                )
                .where(assignment_groups.c.group_id.in_(group_ids))
                .distinct()
            )
        return list(self.session.execute(statement).scalars())

    def list_all(self) -> list[Assignment]:
        return list(
            self.session.execute(
                select(Assignment).order_by(Assignment.created_at.desc())
            ).scalars()
        )

    def create(
        self,
        title: str,
        description: str,
        language: str,
        created_by: uuid.UUID,
        groups: list[Group],
    ) -> Assignment:
        assignment = Assignment(
            title=title.strip(),
            description=description.strip(),
            language=language,
            created_by=created_by,
            groups=list(groups),
        )
        self.session.add(assignment)
        self.session.commit()
        return assignment

    def count(self) -> int:
        return int(
            self.session.execute(select(func.count(Assignment.id))).scalar_one()
        )


class SubmissionRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, submission: Submission) -> Submission:
        self.session.add(submission)
        self.session.commit()
        return submission

    def get(self, submission_id: uuid.UUID) -> Submission | None:
        return self.session.get(Submission, submission_id)

    def list_by_assignment(self, assignment_id: uuid.UUID) -> list[Submission]:
        return list(
            self.session.execute(
                select(Submission)
                .where(Submission.assignment_id == assignment_id)
                .order_by(Submission.created_at.desc())
            ).scalars()
        )

    def list_by_user(self, user_id: uuid.UUID) -> list[Submission]:
        return list(
            self.session.execute(
                select(Submission)
                .where(Submission.user_id == user_id)
                .order_by(Submission.created_at.desc())
            ).scalars()
        )

    def latest_for_user_assignment(
        self, user_id: uuid.UUID, assignment_id: uuid.UUID
    ) -> Submission | None:
        return self.session.execute(
            select(Submission)
            .where(
                Submission.user_id == user_id,
                Submission.assignment_id == assignment_id,
            )
            .order_by(Submission.created_at.desc())
            .limit(1)
        ).scalar_one_or_none()

    def count_by_assignment(self, assignment_id: uuid.UUID) -> int:
        return int(
            self.session.execute(
                select(func.count(Submission.id)).where(
                    Submission.assignment_id == assignment_id
                )
            ).scalar_one()
        )

    def count_by_user_assignment(
        self, user_id: uuid.UUID, assignment_id: uuid.UUID
    ) -> int:
        return int(
            self.session.execute(
                select(func.count(Submission.id)).where(
                    Submission.user_id == user_id,
                    Submission.assignment_id == assignment_id,
                )
            ).scalar_one()
        )

    def count(self) -> int:
        return int(
            self.session.execute(select(func.count(Submission.id))).scalar_one()
        )

    def update_status(self, submission: Submission, status: str) -> None:
        submission.status = status
        self.session.commit()
