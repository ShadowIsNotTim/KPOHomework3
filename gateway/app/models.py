"""SQLAlchemy models owned by the Gateway."""
from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    Boolean,
    Column,
    DateTime,
    ForeignKey,
    SmallInteger,
    String,
    Table,
    Text,
    Uuid,
)
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from common.timeutils import isoformat, utcnow

from .domain import Role


class Base(DeclarativeBase):
    pass


user_groups = Table(
    "user_groups",
    Base.metadata,
    Column("user_id", Uuid, ForeignKey("users.id", ondelete="CASCADE"), primary_key=True),
    Column("group_id", Uuid, ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
)

assignment_groups = Table(
    "assignment_groups",
    Base.metadata,
    Column(
        "assignment_id",
        Uuid,
        ForeignKey("assignments.id", ondelete="CASCADE"),
        primary_key=True,
    ),
    Column("group_id", Uuid, ForeignKey("groups.id", ondelete="CASCADE"), primary_key=True),
)


class User(Base):
    __tablename__ = "users"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    login: Mapped[str] = mapped_column(String(64), unique=True, nullable=False)
    password_hash: Mapped[str] = mapped_column(String(255), nullable=False)
    role: Mapped[int] = mapped_column(SmallInteger, nullable=False, default=Role.STUDENT)
    is_active: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    groups: Mapped[list["Group"]] = relationship(
        secondary=user_groups, back_populates="users", lazy="selectin"
    )

    @property
    def role_enum(self) -> Role:
        return Role.from_value(self.role)

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "login": self.login,
            "role": int(self.role),
            "role_name": self.role_enum.label,
            "is_active": self.is_active,
            "groups": [{"id": str(group.id), "name": group.name} for group in self.groups],
            "created_at": isoformat(self.created_at),
        }


class Group(Base):
    __tablename__ = "groups"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    name: Mapped[str] = mapped_column(String(128), unique=True, nullable=False)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    users: Mapped[list[User]] = relationship(
        secondary=user_groups, back_populates="groups", lazy="selectin"
    )
    assignments: Mapped[list["Assignment"]] = relationship(
        secondary=assignment_groups, back_populates="groups", lazy="selectin"
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "name": self.name,
            "user_count": len(self.users),
        }


class Assignment(Base):
    __tablename__ = "assignments"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    title: Mapped[str] = mapped_column(String(255), nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False, default="")
    language: Mapped[str] = mapped_column(String(16), nullable=False, default="any")
    created_by: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    creator: Mapped[User] = relationship(foreign_keys=[created_by], lazy="joined")
    groups: Mapped[list[Group]] = relationship(
        secondary=assignment_groups, back_populates="assignments", lazy="selectin"
    )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "title": self.title,
            "description": self.description,
            "language": self.language,
            "created_by": str(self.created_by),
            "created_at": isoformat(self.created_at),
            "groups": [{"id": str(group.id), "name": group.name} for group in self.groups],
        }


class Submission(Base):
    __tablename__ = "submissions"

    id: Mapped[uuid.UUID] = mapped_column(Uuid, primary_key=True, default=uuid.uuid4)
    assignment_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("assignments.id"), nullable=False, index=True
    )
    user_id: Mapped[uuid.UUID] = mapped_column(
        Uuid, ForeignKey("users.id"), nullable=False, index=True
    )
    artifact_id: Mapped[uuid.UUID] = mapped_column(Uuid, nullable=False)
    status: Mapped[str] = mapped_column(String(32), nullable=False, default="pending")
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, default=utcnow
    )

    assignment: Mapped[Assignment] = relationship(lazy="joined")
    author: Mapped[User] = relationship(foreign_keys=[user_id], lazy="joined")

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": str(self.id),
            "assignment_id": str(self.assignment_id),
            "assignment_title": self.assignment.title if self.assignment else None,
            "user_id": str(self.user_id),
            "user_login": self.author.login if self.author else None,
            "artifact_id": str(self.artifact_id),
            "status": self.status,
            "created_at": isoformat(self.created_at),
        }

