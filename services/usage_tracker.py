"""Append-only AI generation usage and cost tracking service."""

from __future__ import annotations

import logging
from typing import Any

import db

logger = logging.getLogger("postroom.services.usage")


def record_usage(
    *,
    company_id: int,
    resource_type: str,
    provider: str,
    model: str = "",
    ref_id: int | None = None,
    estimated_cost_usd: float = 0.0,
    actual_cost_usd: float | None = None,
    status: str = "completed",
) -> None:
    try:
        db.insert_usage_event(
            company_id=company_id,
            resource_type=resource_type,
            provider=provider,
            model=model,
            ref_id=ref_id,
            estimated_cost_usd=estimated_cost_usd,
            actual_cost_usd=actual_cost_usd,
            status=status,
        )
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to record usage_event (non-fatal): %s", exc)


def list_recent_usage(*, company_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    return db.list_usage_events(company_id=company_id, limit=limit)
