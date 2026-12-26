"""Server-side entitlement, subscription, spend-cap, and platform-quota enforcement."""

from __future__ import annotations

import os
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import Any

import db


@dataclass(frozen=True)
class EntitlementDecision:
    allowed: bool
    reason: str
    status_code: int = 200
    allow_free: bool = False
    allow_paid_ai: bool = False


def get_subscription_summary(company_id: int) -> dict[str, Any]:
    sub = db.get_latest_subscription(company_id)
    connected = db.count_distinct_connected_platforms(company_id)
    now = datetime.now(timezone.utc)
    if not sub:
        return {
            "has_subscription": False,
            "package_code": None,
            "package_name": None,
            "status": "none",
            "expires_at": None,
            "days_remaining": 0,
            "max_platforms": None,
            "connected_platforms": connected,
            "connected_platform_count": len(connected),
            "allow_free_generation": False,
            "allow_paid_ai": False,
        }

    exp_raw = str(sub.get("expires_at") or "")
    days_remaining = 0
    is_expired = False
    try:
        exp_dt = datetime.fromisoformat(exp_raw.replace("Z", "+00:00"))
        if exp_dt.tzinfo is None:
            exp_dt = exp_dt.replace(tzinfo=timezone.utc)
        delta = exp_dt - now
        days_remaining = max(0, int(delta.total_seconds() // 86400))
        is_expired = exp_dt <= now
    except ValueError:
        is_expired = True

    eff_status = "expired" if (sub.get("status") == "active" and is_expired) else str(sub.get("status") or "expired")
    return {
        "has_subscription": True,
        "subscription_id": int(sub["id"]),
        "package_id": int(sub["package_id"]),
        "package_code": sub.get("package_code"),
        "package_name": sub.get("package_name"),
        "status": eff_status,
        "starts_at": sub.get("starts_at"),
        "expires_at": exp_raw,
        "days_remaining": days_remaining,
        "max_platforms": int(sub.get("max_platforms") or 1),
        "connected_platforms": connected,
        "connected_platform_count": len(connected),
        "allow_free_generation": bool(sub.get("allow_free_generation")) and eff_status == "active",
        "allow_paid_ai": bool(sub.get("allow_paid_ai")) and eff_status == "active",
    }


def check_generation_entitlement(
    company: dict[str, Any],
    *,
    resource_type: str,  # "post" | "image" | "video" | "tts"
    is_paid_provider: bool = False,
) -> EntitlementDecision:
    if not company:
        return EntitlementDecision(False, "Authentication required.", 401)
    if int(company.get("is_admin") or 0) == 1:
        return EntitlementDecision(True, "Admin access granted.", 200, allow_free=True, allow_paid_ai=True)

    approval = str(company.get("approval_status") or "approved").lower()
    if approval == "pending_approval":
        return EntitlementDecision(False, "Your account is awaiting administrator approval.", 403)
    if approval == "rejected":
        reason = str(company.get("suspension_reason") or "").strip()
        return EntitlementDecision(False, f"Your registration was rejected. {reason}".strip(), 403)
    if approval == "suspended":
        reason = str(company.get("suspension_reason") or "").strip()
        return EntitlementDecision(False, f"Your account is suspended. {reason}".strip(), 403)

    company_id = int(company["id"])
    free_enabled = bool(int(company.get("free_generation_enabled") or 0))
    sub = get_subscription_summary(company_id)
    sub_active = sub["status"] == "active"

    if not free_enabled and not sub_active:
        msg = (
            "Your licence has expired. Please renew your subscription or contact an administrator."
            if sub["has_subscription"]
            else "An active subscription is required to generate content. Please contact an administrator."
        )
        return EntitlementDecision(False, msg, 403)

    allow_free = free_enabled or bool(sub.get("allow_free_generation"))
    allow_paid = bool(sub.get("allow_paid_ai"))

    # Enforce VIDEO_FREE_MODE globally
    if resource_type == "video" and is_paid_provider and os.getenv("VIDEO_FREE_MODE", "0").strip() == "1":
        return EntitlementDecision(False, "Paid video providers are disabled while VIDEO_FREE_MODE=1.", 403)

    # Paid external providers require explicit allow_paid_ai (or legacy studio keys for grandfathered image/text within daily caps)
    if is_paid_provider and not allow_paid and not (free_enabled and resource_type in ("post", "image")):
        return EntitlementDecision(
            False,
            f"Your current plan does not include paid external {resource_type} providers.",
            403,
        )

    # Non-video daily caps (apply to all non-admin users)
    since_24h = (datetime.now(timezone.utc) - timedelta(hours=24)).isoformat()
    cap_map = {
        "post": int(os.getenv("TEXT_DAILY_LIMIT", "100")),
        "image": int(os.getenv("IMAGE_DAILY_LIMIT", "50")),
        "tts": int(os.getenv("TTS_DAILY_LIMIT", "100")),
    }
    if resource_type in cap_map:
        used = db.count_usage_events_since(company_id, resource_type=resource_type, since_iso=since_24h)
        if used >= cap_map[resource_type]:
            return EntitlementDecision(False, f"Daily {resource_type} generation limit ({cap_map[resource_type]}) reached.", 429)

    return EntitlementDecision(True, "OK", 200, allow_free=allow_free, allow_paid_ai=allow_paid)


def check_platform_quota(company: dict[str, Any], *, target_platform: str) -> EntitlementDecision:
    if not company:
        return EntitlementDecision(False, "Authentication required.", 401)
    if int(company.get("is_admin") or 0) == 1:
        return EntitlementDecision(True, "Admin access granted.", 200)
    approval = str(company.get("approval_status") or "approved").lower()
    if approval != "approved":
        return EntitlementDecision(False, "Your account must be approved before connecting social accounts.", 403)

    company_id = int(company["id"])
    sub = get_subscription_summary(company_id)
    connected = set(sub["connected_platforms"])
    plat = (target_platform or "").strip().lower()
    # Reconnecting an already-connected platform never consumes an extra slot
    if plat in connected:
        return EntitlementDecision(True, "Platform already connected.", 200)

    free_enabled = bool(int(company.get("free_generation_enabled") or 0))
    if sub["has_subscription"]:
        if sub["status"] != "active" and not free_enabled:
            return EntitlementDecision(False, "Your subscription has expired. Renew before connecting new platforms.", 403)
        max_p = int(sub["max_platforms"] or 1)
        if len(connected) >= max_p:
            return EntitlementDecision(
                False,
                f"Platform limit reached ({len(connected)}/{max_p} connected). Upgrade your package to connect {plat}.",
                403,
            )
    elif not free_enabled:
        return EntitlementDecision(False, "An active subscription is required to connect social platforms.", 403)

    return EntitlementDecision(True, "OK", 200)
