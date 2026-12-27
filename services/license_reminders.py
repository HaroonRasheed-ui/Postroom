"""License expiry reminders for clients and admins (in-app notification + email).

When a reminder goes out depends on the plan the client is on:

    Demo (10 days)          2 days and 1 day before the end
    Quarterly (3 months)    7 days and 1 day before
    Semi-annual (6 months)  15 days, 7 days and 1 day before
    Annual (12 months)      30 days, 15 days and 1 day before
    Custom dates            picked from the license length the same way

On the day a license runs out, the client and the admins get an "expired" notice. Each reminder is sent once
per license (table ``license_reminders``), so restarts and the periodic loop never send it twice. When a license
starts late in its window (for example a 5-day demo), only the reminder for the current window is sent.

Email goes out through the same SMTP settings as password resets (SMTP_HOST, SMTP_PORT, SMTP_USER,
SMTP_PASSWORD, SMTP_FROM). Without SMTP the in-app notifications still work. Admin emails go to
ADMIN_ALERT_EMAILS (comma separated) or, if that is empty, SUPERADMIN_EMAIL.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any

import db
from services import governance as gov

logger = logging.getLogger("postroom.license_reminders")

SCHEDULE: dict[str, list[int]] = {
    "demo": [2, 1],
    "quarterly": [7, 1],
    "semi_annual": [15, 7, 1],
    "annual": [30, 15, 1],
}


def schedule_for(period: str | None, total_days: int | None) -> list[int]:
    """Days-before-expiry thresholds, largest first."""
    if period in SCHEDULE:
        return SCHEDULE[str(period)]
    total = int(total_days or 0)
    if total <= 14:
        return [2, 1]
    if total <= 100:
        return [7, 1]
    if total <= 200:
        return [15, 7, 1]
    return [30, 15, 1]


def _parse(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
    except ValueError:
        return None
    return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def days_left(expires_at: Any, now: datetime | None = None) -> int | None:
    """Whole days until expiry, rounded up (a license ending in 30 hours has 2 days left)."""
    end = _parse(expires_at)
    if not end:
        return None
    seconds = (end - (now or datetime.now(timezone.utc))).total_seconds()
    if seconds <= 0:
        return 0
    return int(-(-seconds // 86400))


def _sent_keys(subscription_id: int) -> set[str]:
    with db.session() as conn:
        rows = conn.execute(
            "SELECT reminder_key FROM license_reminders WHERE subscription_id = ?", (int(subscription_id),)
        ).fetchall()
    return {str(r["reminder_key"]) for r in rows}


def _mark_sent(subscription_id: int, company_id: int, keys: list[str], channels: str) -> None:
    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with db.session() as conn:
        for key in keys:
            try:
                conn.execute(
                    "INSERT INTO license_reminders (subscription_id, company_id, reminder_key, sent_at, channels) "
                    "VALUES (?, ?, ?, ?, ?)",
                    (int(subscription_id), int(company_id), key, now, channels[:120]),
                )
            except Exception:  # noqa: BLE001 - unique index: already recorded by another worker
                pass


def send_email(to: str, subject: str, body: str) -> bool:
    import smtplib
    from email.message import EmailMessage

    host = os.getenv("SMTP_HOST", "").strip()
    if not host or not to:
        return False
    port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
    user = os.getenv("SMTP_USER", "").strip()
    password = (os.getenv("SMTP_PASSWORD", "") or os.getenv("SMTP_PASS", "")).strip()
    sender = os.getenv("SMTP_FROM", "").strip() or user or "noreply@postroom.local"
    msg = EmailMessage()
    msg["Subject"] = subject
    msg["From"] = sender
    msg["To"] = to
    msg.set_content(body)
    try:
        with smtplib.SMTP(host, port, timeout=15) as server:
            server.starttls()
            if user and password:
                server.login(user, password)
            server.send_message(msg)
        return True
    except Exception as exc:  # noqa: BLE001 - email is best effort; in-app notice already sent
        logger.warning("Reminder email to %s failed: %s", to, exc)
        return False


def admin_emails() -> list[str]:
    raw = os.getenv("ADMIN_ALERT_EMAILS", "").strip() or os.getenv("SUPERADMIN_EMAIL", "").strip()
    return [e.strip() for e in raw.split(",") if "@" in e]


def _app_url() -> str:
    return (os.getenv("PUBLIC_BASE_URL") or os.getenv("APP_BASE_URL") or "").rstrip("/")


def _messages(company: dict[str, Any], lic: dict[str, Any], left: int, expired: bool) -> dict[str, str]:
    name = str(company.get("company_name") or "your company")
    plan = f"{lic.get('tier_label')} · {lic.get('period_label')}"
    end = str(lic.get("expires_at") or "")[:10]
    link = _app_url() + "/profile#plan" if _app_url() else "Settings › Plan & license"
    if expired:
        return {
            "client_title": "Your plan has ended",
            "client_text": f"Your {plan} plan ended on {end}. Renew it to keep creating and publishing content.",
            "email_subject": "Your Postroom plan has ended",
            "email_body": (
                f"Hello {name},\n\nYour Postroom {plan} plan ended on {end}. Creating and publishing is paused "
                f"until it is renewed.\n\nRenew or choose a plan here: {link}\n\nThe Postroom team"
            ),
            "admin_text": f"{name}: {plan} plan ended on {end}. Renew or follow up.",
            "admin_subject": f"Expired: {name} ({plan})",
        }
    day_word = "day" if left == 1 else "days"
    demo = lic.get("period") == "demo"
    ask = "Choose a plan to keep going" if demo else "Renew it to avoid any interruption"
    return {
        "client_title": f"Your plan ends in {left} {day_word}",
        "client_text": f"Your {plan} plan ends on {end}. {ask}.",
        "email_subject": f"Your Postroom plan ends in {left} {day_word}",
        "email_body": (
            f"Hello {name},\n\nThis is a reminder that your Postroom {plan} plan ends on {end} "
            f"({left} {day_word} left). {ask}.\n\n"
            f"{'Choose a plan' if demo else 'Renew'} here: {link}\n\nThe Postroom team"
        ),
        "admin_text": f"{name}: {plan} plan ends in {left} {day_word} ({end}).",
        "admin_subject": f"Ending in {left} {day_word}: {name} ({plan})",
    }


def _total_days(lic: dict[str, Any]) -> int | None:
    start, end = _parse(lic.get("starts_at")), _parse(lic.get("expires_at"))
    if start and end:
        return max(1, int((end - start).total_seconds() // 86400))
    return None


def due_reminder(lic: dict[str, Any], sent: set[str], now: datetime | None = None) -> tuple[str, list[str], int] | None:
    """(key to send, keys to record, days left) or None. Pure function, unit-testable."""
    if not lic.get("has_license"):
        return None
    left = days_left(lic.get("expires_at"), now)
    if left is None:
        return None
    if left == 0:
        return ("expired", ["expired"], 0) if "expired" not in sent else None
    start = _parse(lic.get("starts_at"))
    if start and start > (now or datetime.now(timezone.utc)):
        return None  # scheduled license: nothing to remind yet
    steps = schedule_for(lic.get("period"), _total_days(lic))
    hit = [t for t in steps if left <= t]
    if not hit:
        return None
    current = min(hit)
    key = f"d{current}"
    if key in sent:
        return None
    # Record every threshold already passed, so a license that started inside a window sends one reminder.
    return key, [f"d{t}" for t in hit if f"d{t}" not in sent], left


def run_once(now: datetime | None = None) -> dict[str, Any]:
    """Check every client license once; returns what was sent (used by the loop and the admin button)."""
    sent_list: list[dict[str, Any]] = []
    for company in db.list_all_companies():
        if str(company.get("account_type") or "") == "super_admin_workspace" or int(company.get("is_super_admin") or 0):
            continue
        cid = int(company["id"])
        try:
            lic = gov.license_summary(cid)
            sub_id = int(lic.get("subscription_id") or 0)
            if not sub_id:
                continue
            due = due_reminder(lic, _sent_keys(sub_id), now)
            if not due:
                continue
            key, record, left = due
            msg = _messages(company, lic, left, expired=key == "expired")
            # Claim first so two workers never double-send.
            _mark_sent(sub_id, cid, record, "pending")
            gov.notify_client(cid, "license", msg["client_title"], msg["client_text"], link="/profile#plan")
            channels = ["in_app"]
            if send_email(str(company.get("email") or ""), msg["email_subject"], msg["email_body"]):
                channels.append("email")
            db.create_admin_notification(cid, "license_expiring" if key != "expired" else "license_expired",
                                         msg["admin_text"])
            for to in admin_emails():
                send_email(to, msg["admin_subject"], msg["admin_text"] + "\n\nOpen Postroom › Control center › Licenses.")
            with db.session() as conn:
                conn.execute("UPDATE license_reminders SET channels = ? WHERE subscription_id = ? AND channels = ?",
                             (",".join(channels), sub_id, "pending"))
            sent_list.append({"company_id": cid, "company_name": company.get("company_name"), "reminder": key,
                              "days_left": left, "channels": channels})
        except Exception as exc:  # noqa: BLE001 - one bad record must not stop the others
            logger.warning("License reminder check failed for company %s: %s", cid, exc)
    if sent_list:
        logger.info("Sent %d license reminder(s).", len(sent_list))
    return {"ok": True, "sent": sent_list, "email_configured": bool(os.getenv("SMTP_HOST", "").strip())}


def expiring_soon(within_days: int = 30) -> list[dict[str, Any]]:
    """Licenses ending within N days (for the admin view), soonest first."""
    out = []
    for row in gov.list_licenses():
        if row.get("status") != "active":
            continue
        left = days_left(row.get("expires_at"))
        if left is not None and left <= within_days:
            out.append({**row, "days_left": left,
                        "next_reminders": schedule_for(row.get("period"), _total_days(row))})
    return sorted(out, key=lambda r: r["days_left"])


async def reminder_loop(stop_event: Any) -> None:
    """Background task: first check one minute after start, then every LICENSE_REMINDER_INTERVAL_HOURS (6)."""
    import asyncio

    from starlette.concurrency import run_in_threadpool

    try:
        interval = max(0.25, float(os.getenv("LICENSE_REMINDER_INTERVAL_HOURS", "6") or 6)) * 3600
    except ValueError:
        interval = 6 * 3600
    # Ticks every 15 minutes: AI credit settlement / monthly refills each tick, licence reminders every interval.
    tick = min(900.0, interval)
    delay = 60.0
    since_reminders = interval  # run reminders on the first tick
    while not stop_event.is_set():
        try:
            await asyncio.wait_for(stop_event.wait(), timeout=delay)
            return
        except asyncio.TimeoutError:
            pass
        try:
            from services import credits

            await run_in_threadpool(credits.sweep)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Credits sweep failed: %s", exc)
        since_reminders += delay
        if since_reminders >= interval:
            since_reminders = 0.0
            try:
                await run_in_threadpool(run_once)
            except Exception as exc:  # noqa: BLE001
                logger.warning("License reminder run failed: %s", exc)
        delay = tick
