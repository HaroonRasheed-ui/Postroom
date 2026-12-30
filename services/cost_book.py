"""What each job really costs the platform, and the monthly spending limits (platform wide and per client).

Recorded costs:
* image posts: the paid image model's price per picture (free image services cost nothing);
* videos: provider spend recorded on the job as it happens (AI clips, motion clips, presenter);
* writing: optional fixed cost per post (Gemini free tier = 0).

Limits: the super admin sets a platform monthly budget (Credits settings) and can set a monthly limit per client.
At a limit, paid work stops: paid videos are refused, image posts fall back to the free image models and
motion clips are skipped. Checks for paid video jobs take a database row lock, so two jobs started at the same
moment cannot both pass a limit that only one of them fits under.
"""

from __future__ import annotations

import logging
import os
from datetime import datetime, timezone
from typing import Any

import db

logger = logging.getLogger("postroom.costs")

OPENAI_IMAGE_PRICES = {"low": 0.011, "medium": 0.042, "high": 0.167}  # gpt-image-1, 1024 px, USD per picture


def _env_float(name: str, default: float) -> float:
    try:
        return float(os.getenv(name, "") or default)
    except ValueError:
        return default


def image_cost(source: str) -> float:
    """USD the platform pays for one picture made by `source` ("paid:openai", "free:cloudflare", ...)."""
    src = (source or "").lower()
    if not src.startswith("paid:"):
        return 0.0
    if "openai" in src:
        override = os.getenv("COST_OPENAI_IMAGE_USD", "").strip()
        if override:
            return _env_float("COST_OPENAI_IMAGE_USD", 0.042)
        quality = (os.getenv("OPENAI_IMAGE_QUALITY", "medium").strip().lower() or "medium")
        return OPENAI_IMAGE_PRICES.get(quality, OPENAI_IMAGE_PRICES["medium"])
    return _env_float("COST_OTHER_IMAGE_USD", 0.04)


def text_cost() -> float:
    return _env_float("COST_TEXT_PER_POST_USD", 0.0)


def _month_start() -> str:
    now = datetime.now(timezone.utc)
    return now.replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")


def spend_this_month(conn: Any, company_id: int | None = None) -> dict[str, float]:
    """Provider spend this calendar month: videos (recorded or, while running, estimated) plus image posts."""
    start = _month_start()
    where = " AND company_id = ?" if company_id else ""
    params: tuple = (start, int(company_id)) if company_id else (start,)
    vid = conn.execute(
        "SELECT COALESCE(SUM(CASE WHEN actual_cost_usd IS NOT NULL THEN actual_cost_usd "
        "WHEN status IN ('FAILED', 'CANCELLED', 'COMPLETED') THEN 0 ELSE estimated_cost_usd END), 0) "
        f"FROM video_jobs WHERE created_at >= ?{where}",
        params,
    ).fetchone()
    img = conn.execute(
        "SELECT COALESCE(SUM(COALESCE(actual_cost_usd, estimated_cost_usd)), 0) FROM usage_events "
        f"WHERE resource_type IN ('image', 'text') AND created_at >= ?{where}",
        params,
    ).fetchone()
    v, i = float(vid[0] or 0), float(img[0] or 0)
    return {"videos": round(v, 4), "images": round(i, 4), "total": round(v + i, 4)}


def client_limit(company: dict[str, Any] | None) -> float:
    try:
        return float((company or {}).get("monthly_cost_limit_usd") or 0)
    except (TypeError, ValueError):
        return 0.0


def platform_limit() -> float:
    from services import credits

    return float(credits.get_settings().get("monthly_budget_usd") or 0)


def limit_status(company_id: int) -> dict[str, Any]:
    company = db.get_company(int(company_id)) or {}
    with db.session() as conn:
        mine = spend_this_month(conn, int(company_id))
        allp = spend_this_month(conn)
    cl, pl = client_limit(company), platform_limit()
    return {
        "client_spend": mine["total"], "client_limit": cl, "client_reached": bool(cl and mine["total"] >= cl),
        "platform_spend": allp["total"], "platform_limit": pl, "platform_reached": bool(pl and allp["total"] >= pl),
    }


def paid_allowed(company_id: int, extra_usd: float = 0.0) -> tuple[bool, str]:
    """Whether paid work (images, motion) may run now. Never raises."""
    try:
        st = limit_status(company_id)
    except Exception:
        logger.debug("Limit check skipped", exc_info=True)
        return True, ""
    if st["platform_limit"] and st["platform_spend"] + extra_usd > st["platform_limit"]:
        return False, "the platform's monthly AI budget is reached"
    if st["client_limit"] and st["client_spend"] + extra_usd > st["client_limit"]:
        return False, "this client's monthly spending limit is reached"
    return True, ""


def lock_and_check(conn: Any, company_id: int, cost_usd: float) -> None:
    """Inside the job-insert transaction: lock, then check both limits. Raises credits.InsufficientCredits."""
    from services import credits

    if cost_usd <= 0:
        return
    # Row locks held until this transaction commits serialise concurrent paid jobs.
    try:
        cur = conn.execute("UPDATE platform_settings SET updated_at = updated_at WHERE setting_key = 'monthly_budget_usd'")
        if not cur.rowcount:
            conn.execute("INSERT INTO platform_settings (setting_key, setting_value, updated_at) VALUES "
                         "('monthly_budget_usd', 0, ?)", (datetime.now(timezone.utc).isoformat(timespec="seconds"),))
        conn.execute("UPDATE companies SET monthly_cost_limit_usd = monthly_cost_limit_usd WHERE id = ?",
                     (int(company_id),))
    except Exception:
        logger.debug("Limit lock unavailable", exc_info=True)
    pl = platform_limit()
    if pl > 0:
        spent = spend_this_month(conn)["total"]
        if spent + cost_usd > pl:
            _notify_admin(f"Monthly AI budget reached: ${spent:.2f} of ${pl:.2f}. Paid work is paused until you "
                          "raise it in Credits.")
            raise credits.InsufficientCredits("AI videos are paused for the moment (monthly AI budget reached). "
                                              "Free styles still work; your admin has been told.")
    company = dict(conn.execute("SELECT * FROM companies WHERE id = ?", (int(company_id),)).fetchone() or {})
    cl = client_limit(company)
    if cl > 0:
        spent = spend_this_month(conn, int(company_id))["total"]
        if spent + cost_usd > cl:
            _notify_admin(f"{company.get('company_name') or 'A client'} reached its monthly limit "
                          f"(${spent:.2f} of ${cl:.2f}).")
            raise credits.InsufficientCredits("This account's monthly AI spending limit is reached. Free styles "
                                              "still work; ask your admin to raise the limit.")


def _notify_admin(message: str) -> None:
    try:
        with db.session() as conn:
            row = conn.execute("SELECT TOP (1) id FROM companies WHERE is_admin = 1 ORDER BY id").fetchone()
        db.create_admin_notification(int(row[0]) if row else 1, "ai_budget", message)
    except Exception:  # noqa: BLE001
        logger.debug("Admin notification not saved", exc_info=True)


def record_image(company_id: int, draft_id: int | None, source: str, provider: str, model: str = "") -> float:
    from services.usage_tracker import record_usage

    cost = image_cost(source)
    record_usage(company_id=int(company_id), resource_type="image", provider=(source or provider)[:64],
                 model=model, ref_id=draft_id, estimated_cost_usd=cost, actual_cost_usd=cost)
    tc = text_cost()
    if tc:
        record_usage(company_id=int(company_id), resource_type="text", provider="text", model=model,
                     ref_id=draft_id, estimated_cost_usd=tc, actual_cost_usd=tc)
    return cost


def admin_report(days_back_months: int = 0) -> dict[str, Any]:
    """A-01: provider cost, client charges and refunds per client this month, plus jobs with no recorded cost."""
    start = _month_start()
    with db.session() as conn:
        rows = conn.execute(
            "SELECT c.id, c.company_name, c.monthly_cost_limit_usd FROM companies c ORDER BY c.company_name"
        ).fetchall()
        clients = []
        for r in rows:
            cid = int(r["id"])
            sp = spend_this_month(conn, cid)
            charged = conn.execute(
                "SELECT COALESCE(SUM(CASE WHEN kind IN ('hold', 'charge') THEN -delta ELSE 0 END), 0) "
                "- COALESCE(SUM(CASE WHEN kind = 'refund' THEN delta ELSE 0 END), 0), "
                "COALESCE(SUM(CASE WHEN kind = 'refund' THEN delta ELSE 0 END), 0) FROM credit_ledger "
                "WHERE company_id = ? AND created_at >= ?", (cid, start)).fetchone() if _has(conn, "credit_ledger") \
                else (0, 0)
            jobs = conn.execute("SELECT COUNT(*) FROM video_jobs WHERE company_id = ? AND created_at >= ?",
                                (cid, start)).fetchone()[0]
            imgs = conn.execute("SELECT COUNT(*) FROM usage_events WHERE company_id = ? AND resource_type = 'image' "
                                "AND created_at >= ?", (cid, start)).fetchone()[0]
            if not (sp["total"] or jobs or imgs):
                continue
            clients.append({"company_id": cid, "company_name": r["company_name"], "videos": int(jobs or 0),
                            "images": int(imgs or 0), "provider_cost_usd": sp["total"],
                            "video_cost_usd": sp["videos"], "image_cost_usd": sp["images"],
                            "credits_charged": int(charged[0] or 0), "credits_refunded": int(charged[1] or 0),
                            "limit_usd": float(r["monthly_cost_limit_usd"] or 0)})
        unrecorded = conn.execute(
            "SELECT COUNT(*) FROM video_jobs WHERE created_at >= ? AND status = 'COMPLETED' AND actual_cost_usd IS NULL",
            (start,)).fetchone()[0]
        total = spend_this_month(conn)
    return {"month_start": start, "clients": clients, "total": total, "platform_limit_usd": platform_limit(),
            "jobs_without_recorded_cost": int(unrecorded or 0)}


def _has(conn: Any, table: str) -> bool:
    try:
        conn.execute(f"SELECT TOP (1) 1 FROM {table}").fetchone()
        return True
    except Exception:  # noqa: BLE001
        return False
