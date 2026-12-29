"""Tell the super admins when a paid AI provider runs out of credit.

When OpenAI (or another paid provider) refuses work because the account's quota, credit or billing limit is used
up, Postroom keeps going on the free fallbacks, and this module raises the alarm once: an admin notification in
Control center and an email to every super admin (when SMTP is set). Repeats are held back for
PROVIDER_ALERT_HOURS (default 6) per provider, so a busy day does not flood the inbox.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from typing import Any

logger = logging.getLogger("postroom.provider_alerts")

_LOCK = threading.Lock()
_LAST: dict[str, float] = {}


def is_quota_error(exc: BaseException) -> bool:
    """True when the provider refused because the account has no credit/quota left (not a short rate limit)."""
    text = f"{type(exc).__name__} {getattr(exc, 'code', '') or ''} {exc}".lower()
    status = getattr(exc, "status_code", None) or getattr(getattr(exc, "response", None), "status_code", None)
    if status in (402,):
        return True
    if any(w in text for w in ("insufficient_quota", "billing_hard_limit", "billing hard limit", "credit balance",
                               "exceeded your current quota", "account is not active", "payment required")):
        return True
    return status == 429 and any(w in text for w in ("quota", "billing", "credit"))


def report_provider_exhausted(provider: str, detail: str = "", *, company_id: int | None = None,
                              feature: str = "image posts") -> bool:
    """Raise the 'out of credit' alarm for ``provider`` (at most once per PROVIDER_ALERT_HOURS). Never raises.
    Returns True when an alert was sent now."""
    hours = float(os.getenv("PROVIDER_ALERT_HOURS", "6") or 6)
    key = provider.lower()
    with _LOCK:
        if time.monotonic() - _LAST.get(key, -1e9) < hours * 3600:
            return False
        _LAST[key] = time.monotonic()
    name = {"openai": "OpenAI", "gemini": "Google Gemini", "fal": "fal.ai"}.get(key, provider)
    message = (f"{name} has run out of credit or quota, so {feature} are now made with the free fallbacks "
               f"(Cloudflare, Pollinations, Together AI). Add credit to the {name} account to get full quality back."
               + (f" Details: {detail[:300]}" if detail else ""))
    logger.warning("%s", message)
    try:
        import db

        cid = int(company_id) if company_id else _admin_company_id(db)
        if cid:
            db.create_admin_notification(cid, f"{key}_quota_exhausted", message)
    except Exception as exc:  # noqa: BLE001 - the alert must never break the work that triggered it
        logger.warning("Admin notification for %s quota failed: %s", name, exc)
    try:
        from services.license_reminders import admin_emails, send_email

        for to in admin_emails():
            send_email(to, f"Postroom: {name} credit used up", message + "\n\nTop up the account, then nothing else "
                       "is needed: Postroom switches back by itself.")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Email alert for %s quota failed: %s", name, exc)
    return True


def _admin_company_id(db: Any) -> int | None:
    """The super admin workspace, so the alert shows in Control center when no client triggered it."""
    try:
        for c in db.list_all_companies():
            if str(c.get("account_type") or "") == "super_admin_workspace" or int(c.get("is_super_admin") or 0):
                return int(c["id"])
    except Exception:  # noqa: BLE001
        return None
    return None


__all__ = ["is_quota_error", "report_provider_exhausted"]
