"""AI credits wallet.

The super admin pays the AI providers (fal.ai / OpenAI video). Clients spend credits:

* 1 credit = ``credit_usd`` of client price (default $0.10). A job's credits are its provider cost x ``markup``
  divided by ``credit_usd``, rounded up, so every paid video carries the admin's margin.
* Two buckets per client: **plan credits** (granted by the plan every month, unused ones expire at the next
  refill) and **extra credits** (top ups from the admin; they never expire). Spending uses plan credits first.
* A paid job **holds** its credits when it is queued (same transaction as the job insert, so two parallel
  requests can never overspend). When the job finishes the hold is settled: the actual cost is charged and the
  rest goes back. A failed or cancelled job returns everything (``refund_on_failure``).
* Admin accounts and internal workspaces never spend credits.
* Optional ``monthly_budget_usd`` caps what the whole platform may order from the providers in a month.
"""

from __future__ import annotations

import json
import logging
import math
from datetime import datetime, timedelta, timezone
from typing import Any

import db

logger = logging.getLogger(__name__)

DEFAULT_SETTINGS: dict[str, float] = {
    "credit_usd": 0.10,        # client price of one credit
    "markup": 2.0,             # client price = provider cost x markup
    "demo_credits": 20,        # credits for a Demo licence (one time, no refill)
    "monthly_budget_usd": 0.0,  # platform wide provider budget per calendar month (0 = no cap)
    "low_balance_pct": 20,     # alert when the balance falls to this % of the monthly allowance
    "refund_on_failure": 1,    # 1 = failed / cancelled videos cost the client nothing
}
REFILL_DAYS = 30
PAID_PROVIDERS = ("fal", "openai_video")
TERMINAL = ("COMPLETED", "FAILED", "CANCELLED", "EXPIRED")


class InsufficientCredits(Exception):
    """Raised when a client cannot cover a paid job (subclassed into CompanyQuotaError by the caller)."""


# ------------------------------------------------------------------------------------------------ helpers


def _now_dt() -> datetime:
    return datetime.now(timezone.utc)


def _now() -> str:
    return _now_dt().isoformat(timespec="seconds")


def _parse(raw: Any) -> datetime | None:
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(str(raw).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except ValueError:
        return None


def _iso(v: Any) -> Any:
    """SQL Server returns naive UTC datetimes: hand them out as ISO strings with the UTC offset."""
    if isinstance(v, datetime):
        return (v if v.tzinfo else v.replace(tzinfo=timezone.utc)).isoformat(timespec="seconds")
    return v


def _rows(conn: Any, sql: str, params: tuple = ()) -> list[dict[str, Any]]:
    return [{k: _iso(v) for k, v in dict(r).items()} for r in conn.execute(sql, params).fetchall()]


# ------------------------------------------------------------------------------------------------ settings


def get_settings() -> dict[str, float]:
    out = dict(DEFAULT_SETTINGS)
    try:
        with db.session() as conn:
            for r in conn.execute("SELECT setting_key, setting_value FROM platform_settings").fetchall():
                k = str(r[0])
                if k in out:
                    try:
                        out[k] = float(r[1])
                    except (TypeError, ValueError):
                        pass
    except Exception:  # table missing before migration 0010
        logger.debug("platform_settings unavailable", exc_info=True)
    return out


def set_settings(updates: dict[str, Any]) -> dict[str, float]:
    clean: dict[str, float] = {}
    for k, v in (updates or {}).items():
        if k not in DEFAULT_SETTINGS or v is None:
            continue
        val = float(v)
        if k in ("credit_usd", "markup") and val <= 0:
            raise ValueError(f"{k} must be greater than 0.")
        if val < 0:
            raise ValueError(f"{k} cannot be negative.")
        clean[k] = val
    old_demo = int(get_settings()["demo_credits"])
    with db.session() as conn:
        for k, v in clean.items():
            cur = conn.execute("UPDATE platform_settings SET setting_value = ?, updated_at = ? WHERE setting_key = ?",
                               (str(v), _now(), k))
            if not cur.rowcount:
                conn.execute("INSERT INTO platform_settings (setting_key, setting_value, updated_at) VALUES (?, ?, ?)",
                             (k, str(v), _now()))
    if "demo_credits" in clean and int(clean["demo_credits"]) != old_demo:
        sync_demo_allowances()  # one allowance: every demo client's wallet follows the setting
    return get_settings()


def sync_demo_allowances() -> int:
    """Re-apply the demo allowance to every client on a demo licence, so the balance matches the stated amount."""
    done = 0
    for c in db.list_all_companies():
        sub = db.get_latest_subscription(int(c["id"])) or {}
        if str(sub.get("billing_period") or "") == "demo" and str(sub.get("status") or "") == "active" \
                and not is_exempt(c):
            apply_plan(int(c["id"]))
            done += 1
    return done


def credits_for_usd(cost_usd: float, settings: dict[str, float] | None = None) -> int:
    """Credits a provider cost is billed at (cost x markup / credit price, rounded up)."""
    cost = float(cost_usd or 0)
    if cost <= 0:
        return 0
    s = settings or get_settings()
    return max(1, int(math.ceil(round(cost * float(s["markup"]) / float(s["credit_usd"]), 6))))


def is_exempt(company: dict[str, Any] | None) -> bool:
    """Admins and internal workspaces never spend credits."""
    if not company:
        return False
    return int(company.get("is_admin") or 0) == 1 or bool(int(company.get("is_internal") or 0))


# ------------------------------------------------------------------------------------------------ wallet


def _ensure(conn: Any, company_id: int) -> dict[str, Any]:
    row = conn.execute("SELECT * FROM credit_wallets WHERE company_id = ?", (int(company_id),)).fetchone()
    if row is None:
        conn.execute("INSERT INTO credit_wallets (company_id, plan_credits, extra_credits, held_credits, plan_allowance, "
                     "low_alert_sent, updated_at) VALUES (?, 0, 0, 0, 0, 0, ?)", (int(company_id), _now()))
        row = conn.execute("SELECT * FROM credit_wallets WHERE company_id = ?", (int(company_id),)).fetchone()
    return dict(row)


def _ledger(conn: Any, company_id: int, kind: str, delta: int, *, bucket: str = "extra", job_id: int | None = None,
            usd: float | None = None, note: str = "", actor_id: int | None = None) -> None:
    w = conn.execute("SELECT plan_credits, extra_credits FROM credit_wallets WHERE company_id = ?",
                     (int(company_id),)).fetchone()
    bal = int(w[0] or 0) + int(w[1] or 0) if w else 0
    conn.execute(
        "INSERT INTO credit_ledger (company_id, kind, delta, bucket, job_id, usd_cost, note, actor_id, balance_after, "
        "created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        (int(company_id), kind, int(delta), bucket, job_id, usd, note[:300], actor_id, bal, _now()),
    )


def init_missing_wallets() -> int:
    """Clients with an active licence but no wallet yet (e.g. right after upgrading) get their plan credits."""
    with db.session() as conn:
        ids = [int(r[0]) for r in conn.execute(
            "SELECT DISTINCT s.company_id FROM subscriptions s LEFT JOIN credit_wallets w ON w.company_id = s.company_id "
            "WHERE s.status = 'active' AND w.company_id IS NULL").fetchall()]
    for cid in ids:
        try:
            apply_plan(cid)
        except Exception:
            logger.debug("wallet init failed for %s", cid, exc_info=True)
    return len(ids)


def wallet(company_id: int) -> dict[str, Any]:
    """Balance card for the client and the admin."""
    company = db.get_company(int(company_id)) or {}
    s = get_settings()
    with db.session() as conn:
        has = conn.execute("SELECT 1 FROM credit_wallets WHERE company_id = ?", (int(company_id),)).fetchone()
    if not has and not is_exempt(company) and str((db.get_latest_subscription(int(company_id)) or {}).get("status")) == "active":
        apply_plan(int(company_id))
    with db.session() as conn:
        w = _ensure(conn, int(company_id))
        month_start = _now_dt().replace(day=1, hour=0, minute=0, second=0, microsecond=0).isoformat(timespec="seconds")
        used = conn.execute("SELECT COALESCE(SUM(charged), 0) FROM credit_holds WHERE company_id = ? AND status = 'settled' "
                            "AND settled_at >= ?", (int(company_id), month_start)).fetchone()[0]
    plan_c, extra_c = int(w["plan_credits"] or 0), int(w["extra_credits"] or 0)
    allowance = int(w["plan_allowance"] or 0)
    available = plan_c + extra_c
    sub = db.get_latest_subscription(int(company_id)) or {}
    period = str(sub.get("billing_period") or "")
    if is_exempt(company):
        rule = "Admin account: AI credits are not counted."
    elif period == "demo":
        rule = (f"Demo licence: {int(s['demo_credits'])} credits once, whatever the tier. The tier's monthly credits "
                "start with the paid licence.")
    elif sub:
        rule = f"{sub.get('package_name') or 'Plan'}: {int(sub.get('monthly_credits') or 0)} credits every 30 days."
    else:
        rule = "No active licence: no plan credits."
    low = allowance > 0 and available * 100 <= allowance * float(s["low_balance_pct"])
    return {
        "exempt": is_exempt(company),
        "available": available,
        "plan_credits": plan_c,
        "extra_credits": extra_c,
        "held": int(w["held_credits"] or 0),
        "plan_allowance": allowance,
        "used_this_month": int(used or 0),
        "next_refill_at": _iso(w.get("next_refill_at")),
        "low": bool(low) or (allowance == 0 and available < 10),
        "credit_usd": float(s["credit_usd"]),
        "allowance_rule": rule,
    }


def ledger(company_id: int, limit: int = 50) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = _rows(conn, f"SELECT TOP ({int(limit)}) * FROM credit_ledger WHERE company_id = ? ORDER BY id DESC",
                     (int(company_id),))
    labels = {
        "plan_grant": "Monthly plan credits", "plan_reset": "Monthly plan credits renewed",
        "plan_expire": "Plan credits expired", "topup": "Credits added", "adjust": "Credits corrected",
        "hold": "Video", "refund": "Returned (unused or failed video)", "request": "Credit request approved",
    }
    for r in rows:
        r["label"] = labels.get(str(r.get("kind")), str(r.get("kind")))
        if r.get("kind") in ("hold", "refund") and r.get("job_id"):
            r["label"] = f"{r['label']} #{r['job_id']}"
    return rows


def _alert_if_low(company_id: int) -> None:
    try:
        w = wallet(company_id)
        if w["exempt"] or not w["low"]:
            return
        with db.session() as conn:
            cur = conn.execute("UPDATE credit_wallets SET low_alert_sent = 1 WHERE company_id = ? AND low_alert_sent = 0",
                               (int(company_id),))
            first = cur.rowcount == 1
        if not first:
            return
        from services import governance as gov

        name = (db.get_company(int(company_id)) or {}).get("company_name") or f"Client #{company_id}"
        text = ("You have no AI credits left." if w["available"] <= 0
                else f"Only {w['available']} AI credits left.")
        gov.notify_client(int(company_id), "credits", "AI credits running low",
                          f"{text} Free styles still work. Ask for more credits from the credits menu.",
                          link="/profile#credits", ref_type="credits")
        db.create_admin_notification(int(company_id), "credits_low", f"{name}: {text}")
    except Exception:
        logger.debug("low credit alert failed", exc_info=True)


def grant(company_id: int, amount: int, *, note: str = "", actor_id: int | None = None, bucket: str = "extra",
          kind: str = "topup") -> dict[str, Any]:
    """Add (or remove, with a negative amount) credits. Extra credits never expire; plan credits reset monthly."""
    amount = int(amount)
    if amount == 0:
        raise ValueError("Enter a number of credits.")
    col = "plan_credits" if bucket == "plan" else "extra_credits"
    with db.session() as conn:
        w = _ensure(conn, int(company_id))
        cur_val = int(w[col] or 0)
        if cur_val + amount < 0:
            raise ValueError(f"Only {cur_val} {('plan' if bucket == 'plan' else 'extra')} credits can be removed.")
        conn.execute(f"UPDATE credit_wallets SET {col} = {col} + ?, low_alert_sent = 0, updated_at = ? WHERE company_id = ?",
                     (amount, _now(), int(company_id)))
        _ledger(conn, int(company_id), kind if amount > 0 else "adjust", amount, bucket=bucket, note=note,
                actor_id=actor_id)
    if amount > 0:
        from services import governance as gov

        gov.notify_client(int(company_id), "credits", f"{amount} AI credits added",
                          note or "Your admin added AI credits to your account.", link="/profile#credits",
                          ref_type="credits")
    return wallet(company_id)


def apply_plan(company_id: int, *, actor_id: int | None = None) -> dict[str, Any]:
    """Give the current licence's credits (on licence set / renewal). Demo licences get ``demo_credits`` once."""
    sub = db.get_latest_subscription(int(company_id)) or {}
    s = get_settings()
    period = str(sub.get("billing_period") or "")
    allowance = int(s["demo_credits"]) if period == "demo" else int(sub.get("monthly_credits") or 0)
    exp = _parse(sub.get("expires_at"))
    nxt = None if period == "demo" else _now_dt() + timedelta(days=REFILL_DAYS)
    if nxt and exp and exp < nxt:
        nxt = None
    with db.session() as conn:
        w = _ensure(conn, int(company_id))
        delta = allowance - int(w["plan_credits"] or 0)
        conn.execute("UPDATE credit_wallets SET plan_credits = ?, plan_allowance = ?, next_refill_at = ?, "
                     "low_alert_sent = 0, updated_at = ? WHERE company_id = ?",
                     (allowance, allowance, nxt.isoformat(timespec="seconds") if nxt else None, _now(), int(company_id)))
        if delta:
            _ledger(conn, int(company_id), "plan_grant", delta, bucket="plan", actor_id=actor_id,
                    note=f"{sub.get('package_name') or 'Plan'} ({period or 'plan'}): {allowance} credits")
    return wallet(company_id)


def refill_due() -> int:
    """Renew plan credits whose refill date passed; expire them when the licence ended."""
    now = _now_dt()
    done = 0
    with db.session() as conn:
        due = _rows(conn, "SELECT company_id, plan_credits, plan_allowance, next_refill_at FROM credit_wallets "
                          "WHERE next_refill_at IS NOT NULL")
    for w in due:
        at = _parse(w.get("next_refill_at"))
        if not at or at > now:
            continue
        cid = int(w["company_id"])
        sub = db.get_latest_subscription(cid) or {}
        exp = _parse(sub.get("expires_at"))
        active = str(sub.get("status") or "") == "active" and (not exp or exp > now)
        with db.session() as conn:
            if active:
                allowance = int(sub.get("monthly_credits") or w.get("plan_allowance") or 0)
                nxt = at + timedelta(days=REFILL_DAYS)
                while nxt <= now:
                    nxt += timedelta(days=REFILL_DAYS)
                if exp and exp < nxt:
                    nxt = None
                delta = allowance - int(w["plan_credits"] or 0)
                conn.execute("UPDATE credit_wallets SET plan_credits = ?, plan_allowance = ?, next_refill_at = ?, "
                             "low_alert_sent = 0, updated_at = ? WHERE company_id = ?",
                             (allowance, allowance, nxt.isoformat(timespec="seconds") if nxt else None, _now(), cid))
                if delta:
                    _ledger(conn, cid, "plan_reset", delta, bucket="plan", note=f"Monthly renewal: {allowance} credits")
            else:
                old = int(w["plan_credits"] or 0)
                conn.execute("UPDATE credit_wallets SET plan_credits = 0, next_refill_at = NULL, updated_at = ? "
                             "WHERE company_id = ?", (_now(), cid))
                if old:
                    _ledger(conn, cid, "plan_expire", -old, bucket="plan", note="Licence ended")
        done += 1
    return done


# ------------------------------------------------------------------------------------------------ jobs


def platform_spend_this_month(conn: Any) -> float:
    """Everything the platform paid providers this month: videos of every engine (motion clips included) and
    image posts."""
    from services.cost_book import spend_this_month

    return float(spend_this_month(conn)["total"])


def check_budget(conn: Any, cost_usd: float) -> None:
    """Platform wide monthly provider budget (set by the super admin)."""
    s = get_settings()
    cap = float(s["monthly_budget_usd"])
    if cap <= 0 or cost_usd <= 0:
        return
    spent = platform_spend_this_month(conn)
    if spent + cost_usd > cap:
        try:
            row = conn.execute("SELECT TOP (1) id FROM companies WHERE is_admin = 1 ORDER BY id").fetchone()
            db.create_admin_notification(int(row[0]) if row else 1, "ai_budget", f"Monthly AI budget reached: ${spent:.2f} of ${cap:.2f}. "
                                                         "Paid videos are paused until you raise it in Credits.")
        except Exception:
            pass
        raise InsufficientCredits("AI videos are paused for the moment (monthly AI budget reached). "
                                  "Free styles still work; your admin has been told.")


def hold_for_job(conn: Any, *, company_id: int, job_id: int, cost_usd: float) -> int:
    """Reserve a paid job's credits inside the job-insert transaction. Raises InsufficientCredits."""
    company = dict(conn.execute("SELECT * FROM companies WHERE id = ?", (int(company_id),)).fetchone() or {})
    if cost_usd <= 0:
        return 0
    # Platform budget and the client's own monthly limit, under a row lock so parallel jobs cannot overshoot.
    from services.cost_book import lock_and_check

    lock_and_check(conn, int(company_id), cost_usd)
    if is_exempt(company):
        return 0
    need = credits_for_usd(cost_usd)
    w = _ensure(conn, int(company_id))
    plan_c, extra_c = int(w["plan_credits"] or 0), int(w["extra_credits"] or 0)
    if plan_c + extra_c < need:
        raise InsufficientCredits(
            f"This video needs {need} AI credits and you have {plan_c + extra_c}. "
            "Pick a free style, a shorter video or lower quality, or ask your admin for more credits."
        )
    from_plan = min(plan_c, need)
    from_extra = need - from_plan
    cur = conn.execute(
        "UPDATE credit_wallets SET plan_credits = plan_credits - ?, extra_credits = extra_credits - ?, "
        "held_credits = held_credits + ?, updated_at = ? WHERE company_id = ? AND plan_credits >= ? AND extra_credits >= ?",
        (from_plan, from_extra, need, _now(), int(company_id), from_plan, from_extra),
    )
    if cur.rowcount != 1:
        raise InsufficientCredits("Your credits changed while this video was being queued. Please try again.")
    conn.execute("INSERT INTO credit_holds (job_id, company_id, plan_part, extra_part, status, charged, created_at) "
                 "VALUES (?, ?, ?, ?, 'held', 0, ?)", (int(job_id), int(company_id), from_plan, from_extra, _now()))
    _ledger(conn, int(company_id), "hold", -need, bucket="plan" if from_extra == 0 else "mixed", job_id=int(job_id),
            usd=round(float(cost_usd), 4), note=f"{need} credits reserved")
    return need


def settle_job(job_id: int) -> dict[str, Any] | None:
    """Charge a finished job's actual cost from its hold and return the rest (idempotent)."""
    s = get_settings()
    with db.session() as conn:
        hold = conn.execute("SELECT * FROM credit_holds WHERE job_id = ? AND status = 'held'", (int(job_id),)).fetchone()
        if hold is None:
            return None
        hold = dict(hold)
        job = conn.execute("SELECT status, estimated_cost_usd, actual_cost_usd FROM video_jobs WHERE id = ?",
                           (int(job_id),)).fetchone()
        status = str(job["status"]) if job else "FAILED"
        if status not in TERMINAL:
            return None
        total = int(hold["plan_part"]) + int(hold["extra_part"])
        actual = job["actual_cost_usd"] if job else None
        if status == "COMPLETED":
            # A reported actual cost is used as is, including $0 (local / test renders cost nothing).
            cost = float(actual) if actual not in (None, "") else float(job["estimated_cost_usd"] or 0)
            charged = min(total, credits_for_usd(cost, s))
        else:
            # Never charge a single credit when a video fails, is cancelled, or never produces output.
            charged = 0
        if status == "COMPLETED":
            needed = credits_for_usd(cost, s)
            if needed > total:
                logger.warning("Job %s cost %s credits but only %s were reserved; the difference is absorbed.",
                               job_id, needed, total)
        plan_used = min(int(hold["plan_part"]), charged)
        extra_used = charged - plan_used
        plan_back = int(hold["plan_part"]) - plan_used
        extra_back = int(hold["extra_part"]) - extra_used
        cur = conn.execute("UPDATE credit_holds SET status = 'settled', charged = ?, settled_at = ? "
                           "WHERE job_id = ? AND status = 'held'", (charged, _now(), int(job_id)))
        if cur.rowcount != 1:
            return None
        conn.execute("UPDATE credit_wallets SET plan_credits = plan_credits + ?, extra_credits = extra_credits + ?, "
                     "held_credits = held_credits - ?, updated_at = ? WHERE company_id = ?",
                     (plan_back, extra_back, total, _now(), int(hold["company_id"])))
        if plan_back + extra_back:
            why = (f"charged {charged}, rest returned" if status == "COMPLETED"
                   else f"video {status.lower()}, nothing charged" if not charged else f"video {status.lower()}")
            _ledger(conn, int(hold["company_id"]), "refund", plan_back + extra_back, bucket="mixed", job_id=int(job_id),
                    note=why)
    if charged:
        _alert_if_low(int(hold["company_id"]))
    return {"job_id": int(job_id), "charged": charged, "returned": plan_back + extra_back}


def sweep() -> dict[str, int]:
    """Settle holds of finished jobs (safety net for crashes) and renew due plan credits."""
    settled = 0
    try:
        with db.session() as conn:
            ids = [int(r[0]) for r in conn.execute(
                "SELECT h.job_id FROM credit_holds h JOIN video_jobs j ON j.id = h.job_id "
                "WHERE h.status = 'held' AND j.status IN ('COMPLETED', 'FAILED', 'CANCELLED', 'EXPIRED')").fetchall()]
        for jid in ids:
            if settle_job(jid):
                settled += 1
        init_missing_wallets()
        refilled = refill_due()
    except Exception:
        logger.warning("credits sweep failed", exc_info=True)
        return {"settled": settled, "refilled": 0}
    return {"settled": settled, "refilled": refilled}


# ------------------------------------------------------------------------------------------------ requests


def create_request(company_id: int, amount: int, note: str = "") -> int:
    amount = int(amount)
    if amount <= 0 or amount > 100000:
        raise ValueError("Ask for between 1 and 100000 credits.")
    with db.session() as conn:
        pending = conn.execute("SELECT COUNT(*) FROM credit_requests WHERE company_id = ? AND status = 'pending'",
                               (int(company_id),)).fetchone()[0]
        if int(pending):
            raise ValueError("You already have a credit request waiting for your admin.")
        cur = conn.execute("INSERT INTO credit_requests (company_id, amount, note, status, granted, created_at) "
                           "VALUES (?, ?, ?, 'pending', 0, ?)", (int(company_id), amount, note[:500], _now()))
        rid = int(cur.lastrowid or 0)
    name = (db.get_company(int(company_id)) or {}).get("company_name") or f"Client #{company_id}"
    db.create_admin_notification(int(company_id), "credit_request",
                                 f"{name} asked for {amount} AI credits." + (f" Note: {note}" if note else ""))
    return rid


def list_requests(*, status: str | None = "pending", company_id: int | None = None) -> list[dict[str, Any]]:
    where, params = [], []
    if status:
        where.append("r.status = ?")
        params.append(status)
    if company_id:
        where.append("r.company_id = ?")
        params.append(int(company_id))
    sql = ("SELECT TOP (100) r.*, c.company_name FROM credit_requests r JOIN companies c ON c.id = r.company_id "
           + ("WHERE " + " AND ".join(where) if where else "") + " ORDER BY r.id DESC")
    with db.session() as conn:
        return _rows(conn, sql, tuple(params))


def decide_request(request_id: int, *, approve: bool, admin_id: int, amount: int | None = None) -> dict[str, Any]:
    with db.session() as conn:
        r = conn.execute("SELECT * FROM credit_requests WHERE id = ?", (int(request_id),)).fetchone()
        if not r or r["status"] != "pending":
            raise ValueError("Request not found or already handled.")
        r = dict(r)
        give = int(amount if amount is not None else r["amount"]) if approve else 0
        conn.execute("UPDATE credit_requests SET status = ?, granted = ?, admin_id = ?, decided_at = ? WHERE id = ?",
                     ("approved" if approve else "declined", give, int(admin_id), _now(), int(request_id)))
    if approve and give > 0:
        grant(int(r["company_id"]), give, note=f"Credit request #{request_id} approved", actor_id=admin_id,
              kind="request")
    elif not approve:
        from services import governance as gov

        gov.notify_client(int(r["company_id"]), "credits", "Credit request declined",
                          "Your admin declined the request for more AI credits.", link="/profile#credits",
                          ref_type="credits")
    return {"ok": True, "status": "approved" if approve else "declined", "granted": give}


# ------------------------------------------------------------------------------------------------ admin view


def admin_overview(days: int = 30) -> dict[str, Any]:
    """All client wallets plus revenue (credits charged) against provider cost for the period."""
    s = get_settings()
    since = (_now_dt() - timedelta(days=max(1, min(int(days), 366)))).isoformat(timespec="seconds")
    with db.session() as conn:
        wallets = _rows(conn, "SELECT w.*, c.company_name, c.is_admin FROM credit_wallets w "
                              "JOIN companies c ON c.id = w.company_id ORDER BY c.company_name")
        charged = {int(r[0]): int(r[1] or 0) for r in conn.execute(
            "SELECT company_id, SUM(charged) FROM credit_holds WHERE status = 'settled' AND settled_at >= ? "
            "GROUP BY company_id", (since,)).fetchall()}
        month_spend = platform_spend_this_month(conn)
        # Provider cost of the same finished client jobs (what the margin is measured against).
        client_cost = conn.execute(
            "SELECT COALESCE(SUM(CASE WHEN j.actual_cost_usd IS NOT NULL THEN j.actual_cost_usd "
            "WHEN j.status = 'COMPLETED' THEN j.estimated_cost_usd ELSE 0 END), 0) "
            "FROM credit_holds h JOIN video_jobs j ON j.id = h.job_id WHERE h.status = 'settled' AND h.settled_at >= ?",
            (since,)).fetchone()[0]
    for w in wallets:
        w["available"] = int(w["plan_credits"] or 0) + int(w["extra_credits"] or 0)
        w["charged_period"] = charged.get(int(w["company_id"]), 0)
    total_charged = sum(charged.values())
    return {
        "settings": s,
        "wallets": [w for w in wallets if not int(w.get("is_admin") or 0)],
        "credits_charged": total_charged,
        "revenue_usd": round(total_charged * float(s["credit_usd"]), 2),
        "client_cost_usd": round(float(client_cost or 0), 2),
        "provider_spend_month_usd": round(month_spend, 2),
        "budget_usd": float(s["monthly_budget_usd"]),
        "requests": list_requests(status="pending"),
    }


# ------------------------------------------------------------------------------------------------ confidential changes

# Account fields that identify or reach the client: the admin can propose a change, the client must approve it.
CONFIDENTIAL_FIELDS = {"username": "Login username", "contact_number": "Contact number"}


def request_change(*, company_id: int, admin: dict[str, Any], changes: dict[str, Any], reason: str = "") -> int:
    name = str(admin.get("name") or admin.get("company_name") or admin.get("email") or "Taslim admin")
    with db.session() as conn:
        cur = conn.execute(
            "INSERT INTO client_change_requests (company_id, admin_id, admin_name, changes_json, reason, status, created_at) "
            "VALUES (?, ?, ?, ?, ?, 'pending', ?)",
            (int(company_id), int(admin.get("id") or 0), name[:120], json.dumps(changes), reason[:500], _now()),
        )
        rid = int(cur.lastrowid or 0)
    from services import governance as gov

    pretty = ", ".join(f"{CONFIDENTIAL_FIELDS.get(k, k)} to \u201c{v}\u201d" for k, v in changes.items())
    gov.notify_client(int(company_id), "change_request", "Your admin wants to change your account details",
                      f"{name} asked to change {pretty}." + (f" Reason: {reason.rstrip('.')}." if reason else "") +
                      " Nothing changes until you approve.", link="/notifications", ref_type="change_request", ref_id=rid)
    return rid


def list_change_requests(company_id: int, status: str | None = None) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = _rows(conn, "SELECT TOP (40) * FROM client_change_requests WHERE company_id = ? "
                           + ("AND status = ? " if status else "") + "ORDER BY id DESC",
                     (int(company_id), status) if status else (int(company_id),))
    for r in rows:
        try:
            ch = json.loads(r.get("changes_json") or "{}")
        except ValueError:
            ch = {}
        r["changes"] = [{"field": k, "label": CONFIDENTIAL_FIELDS.get(k, k), "value": v} for k, v in ch.items()]
    return rows


def decide_change(request_id: int, *, company_id: int, approve: bool) -> dict[str, Any]:
    with db.session() as conn:
        r = conn.execute("SELECT * FROM client_change_requests WHERE id = ? AND company_id = ?",
                         (int(request_id), int(company_id))).fetchone()
        if not r or r["status"] != "pending":
            raise ValueError("Request not found or already handled.")
        r = dict(r)
        conn.execute("UPDATE client_change_requests SET status = ?, decided_at = ? WHERE id = ?",
                     ("approved" if approve else "declined", _now(), int(request_id)))
    if approve:
        changes = {k: v for k, v in json.loads(r["changes_json"] or "{}").items() if k in CONFIDENTIAL_FIELDS}
        if "username" in changes and changes["username"]:
            other = db.get_company_by_username(str(changes["username"]))
            if other and int(other["id"]) != int(company_id):
                raise ValueError("That username was taken in the meantime. Ask your admin for another one.")
            changes["username"] = str(changes["username"]).strip().lower()
        db.admin_update_company_fields(int(company_id), changes)
    name = (db.get_company(int(company_id)) or {}).get("company_name") or f"Client #{company_id}"
    db.create_admin_notification(int(company_id), "change_" + ("approved" if approve else "declined"),
                                 f"{name} {'approved' if approve else 'declined'} your account change (request #{request_id}).")
    return {"ok": True, "status": "approved" if approve else "declined"}
