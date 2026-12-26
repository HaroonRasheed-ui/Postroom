"""Role-based access control, rate limiting, account lockout, and super-admin bootstrap."""
from __future__ import annotations

import logging
import os
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import bcrypt
from fastapi import Request
from fastapi.responses import JSONResponse

import db

logger = logging.getLogger(__name__)

ROLES = ("member", "company_admin", "super_admin")
_RATE_WINDOW: dict[str, list[float]] = {}
_REVOKED_BEFORE: dict[int, float] = {}


def hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def verify_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


def resolve_role(actor: dict[str, Any] | None) -> str:
    if not actor:
        return "member"
    if bool(actor.get("is_super_admin")) or str(actor.get("role") or "").lower() == "super_admin":
        return "super_admin"
    if bool(actor.get("is_admin")) or str(actor.get("role") or "").lower() == "company_admin":
        return "company_admin"
    return "member"


def require_role(actor: dict[str, Any] | None, *allowed_roles: str) -> JSONResponse | None:
    if not actor:
        return JSONResponse({"ok": False, "message": "Authentication required."}, status_code=401)
    role = resolve_role(actor)
    if role not in allowed_roles:
        return JSONResponse({"ok": False, "message": "Insufficient permissions for this action."}, status_code=403)
    return None


def check_rate_limit(key: str, *, limit: int = 5, window_seconds: int = 60) -> bool:
    """Return True if allowed, False if rate limit exceeded."""
    now = time.monotonic()
    cutoff = now - window_seconds
    entries = [t for t in _RATE_WINDOW.get(key, []) if t > cutoff]
    if len(entries) >= limit:
        _RATE_WINDOW[key] = entries
        return False
    entries.append(now)
    _RATE_WINDOW[key] = entries
    return True


def is_locked(record: dict[str, Any] | None) -> bool:
    if not record:
        return False
    locked_until = str(record.get("locked_until") or "").strip()
    if not locked_until:
        return False
    try:
        dt = datetime.fromisoformat(locked_until)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return datetime.now(timezone.utc) < dt
    except ValueError:
        return False


def record_failed_attempt(user_id: int, current_fails: int) -> bool:
    """Increment failed_logins; lock for 15 minutes at 10 failures. Returns True if locked."""
    next_fails = int(current_fails) + 1
    locked_until = None
    locked = False
    if next_fails >= 10:
        locked_until = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(timespec="seconds")
        locked = True
    db.update_user_login_state(user_id, failed_logins=next_fails, locked_until=locked_until)
    return locked


def clear_failed_attempts(user_id: int) -> None:
    db.update_user_login_state(user_id, clear_lock=True)


def invalidate_company_sessions(company_id: int) -> None:
    _REVOKED_BEFORE[int(company_id)] = time.time()


def is_session_revoked(company_id: int, issued_at: float | None) -> bool:
    cutoff = _REVOKED_BEFORE.get(int(company_id))
    if cutoff is None:
        return False
    if issued_at is None:
        return True
    return float(issued_at) < cutoff


def client_ip(request: Request) -> str:
    fwd = (request.headers.get("x-forwarded-for") or "").split(",")[0].strip()
    if fwd:
        return fwd
    return request.client.host if request.client else ""


def bootstrap_superadmin() -> None:
    email = os.getenv("SUPERADMIN_EMAIL", "").strip().lower()
    password = os.getenv("SUPERADMIN_PASSWORD", "")
    if not email or not password:
        return
    try:
        existing = db.get_user_by_email(email)
        if not existing:
            db.create_user(
                company_id=None,
                name="Platform Super Admin",
                email=email,
                password_hash=hash_password(password),
                role="super_admin",
                must_change_password=True,
            )
            logger.info("Bootstrapped super_admin account for %s", email)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Could not bootstrap super_admin: %s", exc)
