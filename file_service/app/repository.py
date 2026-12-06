"""Artifact repository."""
from __future__ import annotations

import uuid

from sqlalchemy.orm import Session

from .models import Artifact


class ArtifactRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def add(self, artifact: Artifact) -> Artifact:
        self.session.add(artifact)
        self.session.commit()
        return artifact

    def get(self, artifact_id: uuid.UUID) -> Artifact | None:
        return self.session.get(Artifact, artifact_id)

    def delete(self, artifact: Artifact) -> None:
        self.session.delete(artifact)
        self.session.commit()
