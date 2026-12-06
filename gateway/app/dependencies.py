"""Per-request dependency assembly (no global service locator in domain)."""
from __future__ import annotations

from flask import current_app, g

from .services import GatewayService


def get_gateway_service() -> GatewayService:
    return GatewayService(
        session=g.db,
        file_client=current_app.extensions["file_client"],
        analysis_client=current_app.extensions["analysis_client"],
        max_upload_mb=int(current_app.config["MAX_UPLOAD_MB"]),
    )
