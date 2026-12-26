"""Licensing, approvals, client notifications, confidential-data access and two-factor authentication.

Everything here is additive and tenant-scoped:

* **Licenses**: a tier (Starter / Grow / Enterprise = the ``packages`` rows) plus a billing period
  (Demo 10 days, Quarterly, Semi-annual, Annual) with explicit from/to dates on ``subscriptions``.
* **Plan requests**: a client asks for a tier + period (at sign-up or later); an admin approves or rejects.
* **Content approvals**: an admin prepares a post on a client's behalf; nothing is published until the
  client approves it from their notifications.
* **Client notifications**: the client's inbox (approvals, license changes, data-access requests).
* **Data access**: confidential client data (connected accounts, unpublished drafts) is shown to a super
  admin only after the client grants a time-limited request.
* **Two-factor authentication**: RFC 6238 TOTP (Google Authenticator, Microsoft Authenticator, Authy) with
  hashed one-time backup codes, for both client logins and staff (super admin) logins.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import secrets
import struct
import time
from datetime import datetime, timedelta, timezone
from typing import Any

import db

# ------------------------------------------------------------------------------------------- catalogue

BILLING_PERIODS: dict[str, dict[str, Any]] = {
    "demo": {"label": "Demo (10 days)", "days": 10},
    "quarterly": {"label": "Quarterly (3 months)", "days": 90},
    "semi_annual": {"label": "Semi-annual (6 months)", "days": 182},
    "annual": {"label": "Annual (12 months)", "days": 365},
}

TIER_LABELS = {"starter": "Starter", "growth": "Grow", "grow": "Grow", "enterprise": "Enterprise"}


def tier_label(code: str | None) -> str:
    return TIER_LABELS.get(str(code or "").lower(), str(code or "").title() or "None")


def period_days(period: str) -> int:
    return int(BILLING_PERIODS.get(period, BILLING_PERIODS["quarterly"])["days"])


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _parse_dt(raw: Any) -> datetime | None:
    if not raw:
        return None
    s = str(raw).strip()
    try:
        if len(s) == 10:  # YYYY-MM-DD from a date input
            return datetime.fromisoformat(s).replace(tzinfo=timezone.utc)
        dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _rows(conn: Any, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [dict(r) for r in conn.execute(sql, params).fetchall()]


# ------------------------------------------------------------------------------------------- schema

SQLITE_DDL = """
CREATE TABLE IF NOT EXISTS plan_requests (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    package_code TEXT NOT NULL,
    billing_period TEXT NOT NULL,
    status TEXT NOT NULL DEFAULT 'pending',
    note TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL,
    decided_at TEXT,
    decided_by INTEGER
);
CREATE INDEX IF NOT EXISTS idx_plan_requests_status ON plan_requests(status, created_at);
CREATE TABLE IF NOT EXISTS content_approvals (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    requested_by INTEGER,
    requested_by_name TEXT NOT NULL DEFAULT '',
    item_type TEXT NOT NULL,
    item_id INTEGER NOT NULL,
    platforms_json TEXT NOT NULL DEFAULT '[]',
    caption TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    client_note TEXT NOT NULL DEFAULT '',
    result_json TEXT NOT NULL DEFAULT '{}',
    created_at TEXT NOT NULL,
    decided_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_content_approvals_company ON content_approvals(company_id, status, created_at);
CREATE TABLE IF NOT EXISTS client_notifications (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    kind TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL DEFAULT '',
    link TEXT NOT NULL DEFAULT '',
    ref_type TEXT NOT NULL DEFAULT '',
    ref_id INTEGER,
    is_read INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_client_notif_company ON client_notifications(company_id, is_read, created_at);
CREATE TABLE IF NOT EXISTS data_access_requests (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    admin_id INTEGER,
    admin_name TEXT NOT NULL DEFAULT '',
    scope TEXT NOT NULL DEFAULT 'confidential',
    reason TEXT NOT NULL DEFAULT '',
    status TEXT NOT NULL DEFAULT 'pending',
    created_at TEXT NOT NULL,
    decided_at TEXT,
    expires_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_data_access_company ON data_access_requests(company_id, status, created_at);
CREATE TABLE IF NOT EXISTS two_factor (
    id INTEGER PRIMARY KEY,
    subject_type TEXT NOT NULL,
    subject_id INTEGER NOT NULL,
    secret_enc TEXT NOT NULL,
    enabled INTEGER NOT NULL DEFAULT 0,
    backup_codes_json TEXT NOT NULL DEFAULT '[]',
    last_used_step INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_two_factor_subject ON two_factor(subject_type, subject_id);
"""


def ensure_sqlite_tables(conn: Any) -> None:
    """SQLite: create the governance tables and the subscriptions.billing_period column (idempotent).
    SQL Server gets the same schema from Alembic revision 0008."""
    conn.executescript(SQLITE_DDL)
    cols = {row[1] for row in conn.execute("PRAGMA table_info(subscriptions)")}
    if cols and "billing_period" not in cols:
        conn.execute("ALTER TABLE subscriptions ADD COLUMN billing_period TEXT")
    conn.execute("UPDATE packages SET name = 'Grow' WHERE code = 'growth' AND name = 'Growth'")


# ------------------------------------------------------------------------------------------- notifications


def notify_client(company_id: int, kind: str, title: str, message: str = "", *, link: str = "",
                  ref_type: str = "", ref_id: int | None = None) -> int:
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO client_notifications (company_id, kind, title, message, link, ref_type, ref_id, is_read, created_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, 0, ?)",
            (int(company_id), kind, title[:200], message[:1000], link[:300], ref_type[:40], ref_id, _now()),
        )
        return int(cur.lastrowid or 0)


def list_client_notifications(company_id: int, *, limit: int = 60) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = _rows(conn, "SELECT * FROM client_notifications WHERE company_id = ? ORDER BY id DESC", (int(company_id),))
    return rows[:limit]


def unread_client_count(company_id: int) -> int:
    with db.session() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS n FROM client_notifications WHERE company_id = ? AND is_read = 0", (int(company_id),)
        ).fetchone()
    return int(row["n"] if row else 0)


def mark_client_notifications_read(company_id: int, ids: list[int] | None = None) -> None:
    with db.session() as conn:
        if ids:
            for nid in ids:
                conn.execute("UPDATE client_notifications SET is_read = 1 WHERE company_id = ? AND id = ?",
                             (int(company_id), int(nid)))
        else:
            conn.execute("UPDATE client_notifications SET is_read = 1 WHERE company_id = ?", (int(company_id),))


# ------------------------------------------------------------------------------------------- licenses


def set_license(*, company_id: int, package_id: int, billing_period: str, starts_at: str | None,
                expires_at: str | None, admin_id: int, note: str = "") -> dict[str, Any]:
    """Assign a license with explicit from/to dates. Missing dates: from = today, to = from + period."""
    pkg = db.get_package(package_id)
    if not pkg:
        raise ValueError("Package not found.")
    period = billing_period if billing_period in BILLING_PERIODS else "quarterly"
    start = _parse_dt(starts_at) or datetime.now(timezone.utc)
    end = _parse_dt(expires_at) or (start + timedelta(days=period_days(period)))
    if end <= start:
        raise ValueError("The end date must be after the start date.")
    now = _now()
    with db.session() as conn:
        conn.execute(
            "UPDATE subscriptions SET status = 'cancelled', updated_at = ? WHERE company_id = ? AND status = 'active'",
            (now, int(company_id)),
        )
        cur = conn.execute(
            "INSERT INTO subscriptions (company_id, package_id, status, starts_at, expires_at, assigned_by, notes, "
            "created_at, updated_at, billing_period) VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?, ?)",
            (int(company_id), int(package_id), start.isoformat(timespec="seconds"), end.isoformat(timespec="seconds"),
             int(admin_id), note[:500], now, now, period),
        )
        sub_id = int(cur.lastrowid or 0)
        conn.execute(
            "INSERT INTO subscription_events (subscription_id, company_id, event_type, previous_expires_at, new_expires_at, "
            "actor_admin_id, note, created_at) VALUES (?, ?, 'license_set', NULL, ?, ?, ?, ?)",
            (sub_id, int(company_id), end.isoformat(timespec="seconds"), int(admin_id), f"{period}: {note}"[:500], now),
        )
    notify_client(
        company_id, "license", f"Your plan: {tier_label(pkg.get('code'))} · {BILLING_PERIODS[period]['label']}",
        f"Active from {start.date().isoformat()} to {end.date().isoformat()}.", link="/profile#plan",
    )
    return license_summary(company_id)


def license_summary(company_id: int) -> dict[str, Any]:
    """Read-only license card for the client and the admin (tier, period, dates, days left, status)."""
    sub = db.get_latest_subscription(company_id)
    if not sub:
        return {"has_license": False, "status": "none", "tier": None, "tier_label": "No plan", "period": None,
                "period_label": "", "starts_at": None, "expires_at": None, "days_remaining": 0, "max_platforms": 0}
    period = ""
    try:
        with db.session() as conn:
            row = conn.execute("SELECT billing_period FROM subscriptions WHERE id = ?", (int(sub["id"]),)).fetchone()
        period = str((row["billing_period"] if row else "") or "")
    except Exception:  # noqa: BLE001 - column added by migration 0008; older DBs just show no period
        period = ""
    end = _parse_dt(sub.get("expires_at"))
    now = datetime.now(timezone.utc)
    days = max(0, int(((end - now).total_seconds()) // 86400)) if end else 0
    status = str(sub.get("status") or "active")
    start = _parse_dt(sub.get("starts_at"))
    if status == "active" and end and end <= now:
        status = "expired"
    elif status == "active" and start and start > now:
        status = "scheduled"
    return {
        "has_license": True,
        "subscription_id": int(sub["id"]),
        "status": status,
        "tier": sub.get("package_code"),
        "tier_label": tier_label(sub.get("package_code")),
        "period": period or None,
        "period_label": BILLING_PERIODS.get(period, {}).get("label", "Custom"),
        "starts_at": sub.get("starts_at"),
        "expires_at": sub.get("expires_at"),
        "days_remaining": days,
        "max_platforms": int(sub.get("max_platforms") or 0),
        "allow_paid_ai": bool(sub.get("allow_paid_ai")),
    }


def list_licenses() -> list[dict[str, Any]]:
    out = []
    for c in db.list_all_companies():
        if str(c.get("account_type") or "") == "super_admin_workspace":
            continue
        out.append({"company_id": int(c["id"]), "company_name": c.get("company_name"), "email": c.get("email"),
                    "approval_status": c.get("approval_status"), **license_summary(int(c["id"]))})
    return out


# ------------------------------------------------------------------------------------------- plan requests


def create_plan_request(company_id: int, package_code: str, billing_period: str, note: str = "") -> int:
    code = str(package_code or "").strip().lower()
    if code == "grow":
        code = "growth"
    if not db.get_package(code=code):
        raise ValueError("Choose Starter, Grow or Enterprise.")
    period = billing_period if billing_period in BILLING_PERIODS else "demo"
    with db.session() as conn:
        conn.execute("UPDATE plan_requests SET status = 'superseded' WHERE company_id = ? AND status = 'pending'",
                     (int(company_id),))
        cur = conn.execute(
            "INSERT INTO plan_requests (company_id, package_code, billing_period, status, note, created_at) "
            "VALUES (?, ?, ?, 'pending', ?, ?)",
            (int(company_id), code, period, note[:500], _now()),
        )
        rid = int(cur.lastrowid or 0)
    company = db.get_company(company_id) or {}
    db.create_admin_notification(
        int(company_id), "plan_request",
        f"{company.get('company_name') or 'A client'} requested the {tier_label(code)} plan, "
        f"{BILLING_PERIODS[period]['label']}.",
    )
    return rid


def list_plan_requests(*, status: str | None = "pending", company_id: int | None = None) -> list[dict[str, Any]]:
    sql = "SELECT * FROM plan_requests"
    where, params = [], []
    if status:
        where.append("status = ?")
        params.append(status)
    if company_id:
        where.append("company_id = ?")
        params.append(int(company_id))
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC"
    with db.session() as conn:
        rows = _rows(conn, sql, tuple(params))
    for r in rows:
        c = db.get_company(int(r["company_id"])) or {}
        r["company_name"] = c.get("company_name")
        r["email"] = c.get("email")
        r["approval_status"] = c.get("approval_status")
        r["tier_label"] = tier_label(r.get("package_code"))
        r["period_label"] = BILLING_PERIODS.get(str(r.get("billing_period")), {}).get("label", "")
    return rows


def decide_plan_request(request_id: int, *, approve: bool, admin_id: int, starts_at: str | None = None,
                        expires_at: str | None = None, note: str = "") -> dict[str, Any]:
    with db.session() as conn:
        row = conn.execute("SELECT * FROM plan_requests WHERE id = ?", (int(request_id),)).fetchone()
    if not row:
        raise ValueError("Request not found.")
    req = dict(row)
    if req["status"] != "pending":
        raise ValueError("This request was already handled.")
    with db.session() as conn:
        conn.execute("UPDATE plan_requests SET status = ?, decided_at = ?, decided_by = ? WHERE id = ?",
                     ("approved" if approve else "rejected", _now(), int(admin_id), int(request_id)))
    cid = int(req["company_id"])
    if not approve:
        notify_client(cid, "license", "Plan request declined",
                      note or "Your plan request was not approved. Contact us for details.", link="/profile#plan")
        return {"ok": True, "status": "rejected"}
    pkg = db.get_package(code=req["package_code"])
    if not pkg:
        raise ValueError("The requested tier no longer exists.")
    company = db.get_company(cid) or {}
    if str(company.get("approval_status") or "") == "pending_approval":
        db.set_company_approval(cid, approval_status="approved", admin_id=int(admin_id))
        db.set_company_free_generation(cid, True)
    lic = set_license(company_id=cid, package_id=int(pkg["id"]), billing_period=str(req["billing_period"]),
                      starts_at=starts_at, expires_at=expires_at, admin_id=int(admin_id), note=note or "Plan request approved")
    return {"ok": True, "status": "approved", "license": lic}


# ------------------------------------------------------------------------------------------- content approvals


def request_content_approval(*, company_id: int, admin: dict[str, Any], item_type: str, item_id: int,
                             platforms: list[str], caption: str) -> int:
    if item_type not in ("draft", "video_job"):
        raise ValueError("Unknown content type.")
    name = str(admin.get("name") or admin.get("company_name") or "Postroom team")
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO content_approvals (company_id, requested_by, requested_by_name, item_type, item_id, "
            "platforms_json, caption, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, 'pending', ?)",
            (int(company_id), int(admin.get("id") or 0), name[:120], item_type, int(item_id),
             json.dumps([str(p) for p in platforms][:6]), caption[:5000], _now()),
        )
        aid = int(cur.lastrowid or 0)
    where = ", ".join(platforms) if platforms else "your channels"
    notify_client(company_id, "content_approval", "New post waiting for your approval",
                  f"{name} prepared a post for {where}. Review it and approve or reject.",
                  link="/notifications", ref_type="content_approval", ref_id=aid)
    return aid


def list_content_approvals(*, company_id: int | None = None, status: str | None = None) -> list[dict[str, Any]]:
    sql, where, params = "SELECT * FROM content_approvals", [], []
    if company_id:
        where.append("company_id = ?")
        params.append(int(company_id))
    if status:
        where.append("status = ?")
        params.append(status)
    if where:
        sql += " WHERE " + " AND ".join(where)
    sql += " ORDER BY id DESC"
    with db.session() as conn:
        rows = _rows(conn, sql, tuple(params))
    for r in rows:
        try:
            r["platforms"] = json.loads(r.get("platforms_json") or "[]")
        except ValueError:
            r["platforms"] = []
        try:
            r["result"] = json.loads(r.get("result_json") or "{}")
        except ValueError:
            r["result"] = {}
        r["preview_url"] = (f"/media/{r['item_id']}" if r["item_type"] == "draft"
                            else f"/api/video/jobs/{r['item_id']}/download")
        c = db.get_company(int(r["company_id"])) or {}
        r["company_name"] = c.get("company_name")
    return rows


def get_content_approval(approval_id: int) -> dict[str, Any] | None:
    rows = [r for r in list_content_approvals() if int(r["id"]) == int(approval_id)]
    return rows[0] if rows else None


def decide_content_approval(approval_id: int, *, company_id: int, approve: bool, note: str = "",
                            publish_fn: Any = None) -> dict[str, Any]:
    item = get_content_approval(approval_id)
    if not item or int(item["company_id"]) != int(company_id):
        raise ValueError("Approval request not found.")
    if item["status"] != "pending":
        raise ValueError("This post was already handled.")
    result: dict[str, Any] = {}
    status = "rejected"
    if approve:
        status = "approved"
        if publish_fn is not None:
            try:
                result = publish_fn(item) or {}
                status = "published" if result.get("ok") else "approved"
            except Exception as exc:  # noqa: BLE001 - approval stands; publishing can be retried
                result = {"ok": False, "message": str(exc)}
    with db.session() as conn:
        conn.execute(
            "UPDATE content_approvals SET status = ?, client_note = ?, decided_at = ?, result_json = ? WHERE id = ?",
            (status, note[:1000], _now(), json.dumps(result, default=str)[:4000], int(approval_id)),
        )
    company = db.get_company(company_id) or {}
    db.create_admin_notification(
        int(company_id), "content_" + ("approved" if approve else "rejected"),
        f"{company.get('company_name') or 'Client'} {'approved' if approve else 'rejected'} post #{approval_id}"
        + (f": {note}" if note else "."),
    )
    return {"ok": True, "status": status, "result": result}


# ------------------------------------------------------------------------------------------- data access


def request_data_access(*, company_id: int, admin: dict[str, Any], reason: str, scope: str = "confidential") -> int:
    name = str(admin.get("name") or admin.get("company_name") or "Postroom admin")
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO data_access_requests (company_id, admin_id, admin_name, scope, reason, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (int(company_id), int(admin.get("id") or 0), name[:120], scope[:40], reason[:500], _now()),
        )
        rid = int(cur.lastrowid or 0)
    notify_client(company_id, "data_access", "Access request to your confidential data",
                  f"{name} asked to view your confidential data (connected accounts and unpublished drafts). "
                  f"Reason: {reason or 'support'}", link="/notifications", ref_type="data_access", ref_id=rid)
    return rid


def decide_data_access(request_id: int, *, company_id: int, approve: bool, hours: int = 24) -> dict[str, Any]:
    with db.session() as conn:
        row = conn.execute("SELECT * FROM data_access_requests WHERE id = ? AND company_id = ?",
                           (int(request_id), int(company_id))).fetchone()
        if not row or row["status"] != "pending":
            raise ValueError("Request not found or already handled.")
        exp = (datetime.now(timezone.utc) + timedelta(hours=max(1, min(168, hours)))).isoformat(timespec="seconds")
        conn.execute("UPDATE data_access_requests SET status = ?, decided_at = ?, expires_at = ? WHERE id = ?",
                     ("granted" if approve else "denied", _now(), exp if approve else None, int(request_id)))
    db.create_admin_notification(int(company_id), "data_access_" + ("granted" if approve else "denied"),
                                 f"Client {'granted' if approve else 'denied'} confidential data access (request #{request_id}).")
    return {"ok": True, "status": "granted" if approve else "denied"}


def data_access_state(company_id: int) -> dict[str, Any]:
    with db.session() as conn:
        rows = _rows(conn, "SELECT * FROM data_access_requests WHERE company_id = ? ORDER BY id DESC", (int(company_id),))
    now = datetime.now(timezone.utc)
    for r in rows:
        if r["status"] == "granted":
            exp = _parse_dt(r.get("expires_at"))
            if exp and exp > now:
                return {"granted": True, "expires_at": r.get("expires_at"), "pending": False, "request_id": r["id"]}
            break
    pending = next((r for r in rows if r["status"] == "pending"), None)
    return {"granted": False, "pending": bool(pending), "request_id": pending["id"] if pending else None}


def list_data_access_requests(company_id: int) -> list[dict[str, Any]]:
    with db.session() as conn:
        return _rows(conn, "SELECT * FROM data_access_requests WHERE company_id = ? ORDER BY id DESC", (int(company_id),))[:40]


# ------------------------------------------------------------------------------------------- two-factor (TOTP)

TOTP_STEP = 30
TOTP_DIGITS = 6


def _b32_secret() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii").rstrip("=")


def _totp_at(secret_b32: str, step: int) -> str:
    key = base64.b32decode(secret_b32 + "=" * (-len(secret_b32) % 8), casefold=True)
    digest = hmac.new(key, struct.pack(">Q", int(step)), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF) % (10 ** TOTP_DIGITS)
    return str(code).zfill(TOTP_DIGITS)


def totp_now(secret_b32: str, at: float | None = None) -> str:
    return _totp_at(secret_b32, int((at if at is not None else time.time()) // TOTP_STEP))


def _verify_totp(secret_b32: str, code: str, *, last_step: int = 0, window: int = 1) -> int | None:
    """Matching time step (prevents reuse of the same code) or None."""
    clean = "".join(ch for ch in str(code or "") if ch.isdigit())
    if len(clean) != TOTP_DIGITS:
        return None
    cur = int(time.time() // TOTP_STEP)
    for step in range(cur - window, cur + window + 1):
        if step > last_step and hmac.compare_digest(_totp_at(secret_b32, step), clean):
            return step
    return None


def _enc(secret: str) -> str:
    from video.social.crypto import encrypt_token

    return encrypt_token(secret)


def _dec(token: str) -> str:
    from video.social.crypto import decrypt_token

    return decrypt_token(token)


def _hash_code(code: str) -> str:
    pepper = os.getenv("SESSION_SECRET", "postroom")
    return hashlib.sha256(f"{pepper}:{code.strip().upper()}".encode()).hexdigest()


def _tf_row(subject_type: str, subject_id: int) -> dict[str, Any] | None:
    with db.session() as conn:
        row = conn.execute("SELECT * FROM two_factor WHERE subject_type = ? AND subject_id = ?",
                           (subject_type, int(subject_id))).fetchone()
    return dict(row) if row else None


def two_factor_enabled(subject_type: str, subject_id: int) -> bool:
    try:
        row = _tf_row(subject_type, subject_id)
    except Exception:  # noqa: BLE001 - table missing until the migration runs: 2FA simply off
        return False
    return bool(row and int(row.get("enabled") or 0) == 1)


def start_two_factor_setup(subject_type: str, subject_id: int, account_label: str) -> dict[str, Any]:
    secret = _b32_secret()
    now = _now()
    with db.session() as conn:
        if _tf_row(subject_type, subject_id):
            conn.execute("UPDATE two_factor SET secret_enc = ?, enabled = 0, backup_codes_json = '[]', last_used_step = 0, "
                         "updated_at = ? WHERE subject_type = ? AND subject_id = ?",
                         (_enc(secret), now, subject_type, int(subject_id)))
        else:
            conn.execute("INSERT INTO two_factor (subject_type, subject_id, secret_enc, enabled, backup_codes_json, "
                         "last_used_step, created_at, updated_at) VALUES (?, ?, ?, 0, '[]', 0, ?, ?)",
                         (subject_type, int(subject_id), _enc(secret), now, now))
    from urllib.parse import quote

    issuer = "Postroom"
    label = quote(f"{issuer}:{account_label}")
    uri = f"otpauth://totp/{label}?secret={secret}&issuer={issuer}&algorithm=SHA1&digits=6&period=30"
    grouped = " ".join(secret[i:i + 4] for i in range(0, len(secret), 4))
    return {"secret": secret, "secret_grouped": grouped, "otpauth_uri": uri}


def confirm_two_factor_setup(subject_type: str, subject_id: int, code: str) -> list[str]:
    row = _tf_row(subject_type, subject_id)
    if not row:
        raise ValueError("Start the setup first.")
    step = _verify_totp(_dec(row["secret_enc"]), code)
    if step is None:
        raise ValueError("That code is not right. Check the time on your phone and try the newest code.")
    codes = [f"{secrets.token_hex(2).upper()}-{secrets.token_hex(2).upper()}" for _ in range(8)]
    with db.session() as conn:
        conn.execute("UPDATE two_factor SET enabled = 1, backup_codes_json = ?, last_used_step = ?, updated_at = ? "
                     "WHERE subject_type = ? AND subject_id = ?",
                     (json.dumps([_hash_code(c) for c in codes]), step, _now(), subject_type, int(subject_id)))
    return codes


def verify_two_factor(subject_type: str, subject_id: int, code: str) -> bool:
    row = _tf_row(subject_type, subject_id)
    if not row or int(row.get("enabled") or 0) != 1:
        return True
    clean = str(code or "").strip()
    step = _verify_totp(_dec(row["secret_enc"]), clean, last_step=int(row.get("last_used_step") or 0))
    if step is not None:
        with db.session() as conn:
            conn.execute("UPDATE two_factor SET last_used_step = ?, updated_at = ? WHERE id = ?", (step, _now(), row["id"]))
        return True
    hashes = json.loads(row.get("backup_codes_json") or "[]")
    h = _hash_code(clean)
    if h in hashes:
        hashes.remove(h)
        with db.session() as conn:
            conn.execute("UPDATE two_factor SET backup_codes_json = ?, updated_at = ? WHERE id = ?",
                         (json.dumps(hashes), _now(), row["id"]))
        return True
    return False


def disable_two_factor(subject_type: str, subject_id: int) -> None:
    with db.session() as conn:
        conn.execute("DELETE FROM two_factor WHERE subject_type = ? AND subject_id = ?", (subject_type, int(subject_id)))


def two_factor_status(subject_type: str, subject_id: int) -> dict[str, Any]:
    try:
        row = _tf_row(subject_type, subject_id)
    except Exception:  # noqa: BLE001
        row = None
    enabled = bool(row and int(row.get("enabled") or 0) == 1)
    left = len(json.loads(row.get("backup_codes_json") or "[]")) if enabled and row else 0
    return {"enabled": enabled, "backup_codes_left": left}
