"""AI credits (wallet, requests, admin top ups and settings) and client approval of confidential account changes."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import db
from routers.admin_router import _client_ip, require_admin, require_super_admin
from services import credits

logger = logging.getLogger("postroom.credits")
router = APIRouter()


def _client(request: Request) -> dict[str, Any]:
    cid = request.session.get("company_id")
    company = db.get_company(int(cid)) if cid else None
    if not company:
        raise HTTPException(status_code=401, detail="Sign in again.")
    return company


def _bad(exc: Exception, code: int = 400) -> JSONResponse:
    return JSONResponse({"ok": False, "message": str(exc)}, status_code=code)


# ------------------------------------------------------------------------------------------- client


@router.get("/api/me/credits")
def my_credits(request: Request):
    company = _client(request)
    cid = int(company["id"])
    pending = credits.list_requests(status="pending", company_id=cid)
    return {"ok": True, "wallet": credits.wallet(cid), "ledger": credits.ledger(cid, 25),
            "pending_request": pending[0] if pending else None}


class CreditRequestPayload(BaseModel):
    amount: int
    note: str = ""


@router.post("/api/me/credit-request")
def my_credit_request(payload: CreditRequestPayload, request: Request):
    company = _client(request)
    try:
        rid = credits.create_request(int(company["id"]), payload.amount, payload.note.strip())
    except ValueError as exc:
        return _bad(exc)
    return {"ok": True, "request_id": rid}


class ChangeDecision(BaseModel):
    approve: bool


@router.get("/api/me/change-requests")
def my_change_requests(request: Request):
    company = _client(request)
    return {"ok": True, "items": credits.list_change_requests(int(company["id"]))}


@router.post("/api/change-requests/{request_id}/decide")
def decide_change_request(request_id: int, payload: ChangeDecision, request: Request):
    company = _client(request)
    if request.session.get("impersonator_id"):
        return _bad(ValueError("Only the client can answer this request."), 403)
    try:
        return credits.decide_change(request_id, company_id=int(company["id"]), approve=payload.approve)
    except ValueError as exc:
        return _bad(exc)


# ------------------------------------------------------------------------------------------- admin


@router.get("/api/admin/credits")
def admin_credits(days: int = 30, admin: dict[str, Any] = Depends(require_admin)):
    return {"ok": True, **credits.admin_overview(days)}


@router.get("/api/admin/clients/{company_id}/credits")
def admin_client_credits(company_id: int, admin: dict[str, Any] = Depends(require_admin)):
    if not db.get_company(company_id):
        raise HTTPException(status_code=404, detail="Client not found.")
    return {"ok": True, "wallet": credits.wallet(company_id), "ledger": credits.ledger(company_id, 100),
            "requests": credits.list_requests(status=None, company_id=company_id)[:20],
            "change_requests": credits.list_change_requests(company_id)[:10]}


class GrantPayload(BaseModel):
    amount: int
    note: str = ""
    bucket: str = "extra"  # "extra" (never expires) | "plan" (resets at the monthly refill)


@router.post("/api/admin/clients/{company_id}/credits")
def admin_grant_credits(company_id: int, payload: GrantPayload, request: Request,
                        admin: dict[str, Any] = Depends(require_super_admin)):
    if not db.get_company(company_id):
        raise HTTPException(status_code=404, detail="Client not found.")
    try:
        w = credits.grant(company_id, payload.amount, note=payload.note.strip(), actor_id=int(admin.get("id") or 0),
                          bucket="plan" if payload.bucket == "plan" else "extra")
    except ValueError as exc:
        return _bad(exc)
    db.insert_admin_audit_log(actor_admin_id=int(admin["id"]), target_company_id=int(company_id), action="credits_grant",
                              before={}, after={"amount": payload.amount, "bucket": payload.bucket, "note": payload.note},
                              ip_address=_client_ip(request))
    return {"ok": True, "wallet": w}


@router.post("/api/admin/clients/{company_id}/credits/apply-plan")
def admin_apply_plan(company_id: int, admin: dict[str, Any] = Depends(require_super_admin)):
    return {"ok": True, "wallet": credits.apply_plan(company_id, actor_id=int(admin.get("id") or 0))}


class SettingsPayload(BaseModel):
    credit_usd: float | None = None
    markup: float | None = None
    demo_credits: float | None = None
    monthly_budget_usd: float | None = None
    low_balance_pct: float | None = None
    refund_on_failure: float | None = None


@router.put("/api/admin/credit-settings")
def admin_credit_settings(payload: SettingsPayload, request: Request, admin: dict[str, Any] = Depends(require_super_admin)):
    try:
        s = credits.set_settings(payload.model_dump())
    except ValueError as exc:
        return _bad(exc)
    db.insert_admin_audit_log(actor_admin_id=int(admin["id"]), action="credit_settings", before={},
                              after={k: v for k, v in payload.model_dump().items() if v is not None},
                              ip_address=_client_ip(request))
    return {"ok": True, "settings": s}


class RequestDecision(BaseModel):
    approve: bool
    amount: int | None = None


@router.post("/api/admin/credit-requests/{request_id}/decide")
def admin_decide_credit_request(request_id: int, payload: RequestDecision,
                                admin: dict[str, Any] = Depends(require_super_admin)):
    try:
        return credits.decide_request(request_id, approve=payload.approve, admin_id=int(admin.get("id") or 0),
                                      amount=payload.amount)
    except ValueError as exc:
        return _bad(exc)


@router.get("/api/credits/quote")
def credit_quote(cost_usd: float, request: Request):
    """Credits a provider cost is billed at, and whether the signed-in client can cover it."""
    company = _client(request)
    w = credits.wallet(int(company["id"]))
    need = 0 if w["exempt"] else credits.credits_for_usd(cost_usd)
    return {"ok": True, "credits": need, "available": w["available"], "exempt": w["exempt"],
            "enough": w["exempt"] or w["available"] >= need}


# ------------------------------------------------------------------------------------------- system health


@router.get("/api/admin/health")
def admin_health(admin: dict[str, Any] = Depends(require_admin)):
    """One look at every integration: green = ready, amber = optional / limited, red = broken."""
    import os

    def env(*names: str) -> bool:
        return all(bool(os.getenv(n, "").strip()) for n in names)

    checks: list[dict[str, Any]] = []

    def add(key: str, label: str, state: str, detail: str) -> None:
        checks.append({"key": key, "label": label, "state": state, "detail": detail})

    try:
        with db.session() as conn:
            conn.execute("SELECT 1").fetchone()
        add("db", "Database (SQL Server)", "ok", "Connected.")
    except Exception as exc:  # noqa: BLE001
        add("db", "Database (SQL Server)", "error", f"Not reachable: {str(exc)[:120]}")

    # Which code made the latest videos: a worker running other (older) code is the usual reason fixes never
    # show up in new videos.
    try:
        from video.version import CODE_VERSION, describe

        with db.session() as conn:
            recent = [dict(r) for r in conn.execute(
                "SELECT TOP (8) id, worker_id, status, created_at FROM video_jobs WHERE worker_id IS NOT NULL "
                "ORDER BY id DESC").fetchall()]
        stale = [r for r in recent if f"-v{CODE_VERSION}" not in str(r.get("worker_id") or "")]
        latest = recent[0] if recent else None
        if not recent:
            add("code", "Video code version", "ok", f"App code {describe()}. No video made yet.")
        elif latest and f"-v{CODE_VERSION}" in str(latest.get("worker_id") or ""):
            add("code", "Video code version", "ok",
                f"Latest video #{latest['id']} was made with this app's code ({describe()}).")
        else:
            who = str(latest.get("worker_id") or "?")
            add("code", "Video code version", "error",
                f"Video #{latest['id']} was made by worker \"{who}\", which runs OLDER code than this app "
                f"({describe()}). Stop every other python / worker process (Task Manager or "
                f"taskkill /PID <pid> /F, the number after the computer name), then restart the app."
                + (f" {len(stale)} of the last {len(recent)} videos came from other code." if len(stale) > 1 else ""))
    except Exception as exc:  # noqa: BLE001
        add("code", "Video code version", "warn", str(exc)[:120])

    try:
        from video.jobs import get_worker_queue_counts

        q = get_worker_queue_counts()
        embedded = os.getenv("VIDEO_WORKER_EMBEDDED", "").strip().lower() in ("1", "true", "yes")
        if q.get("paused"):
            add("worker", "Video worker", "warn", "Paused by an admin.")
        else:
            add("worker", "Video worker", "ok" if embedded else "warn",
                f"{'Running inside the app' if embedded else 'Separate process (python -m video.worker)'} · "
                f"{q.get('active_count', 0)} active, {q.get('queued_count', 0)} queued.")
    except Exception as exc:  # noqa: BLE001
        add("worker", "Video worker", "error", str(exc)[:120])

    free = os.getenv("VIDEO_FREE_MODE", "0").strip() == "1"
    if free:
        add("fal", "AI video (fal.ai)", "warn", "VIDEO_FREE_MODE=1: every video uses the free engine.")
    else:
        add("fal", "AI video (fal.ai)", "ok" if env("FAL_KEY") else "warn",
            "Key set. Check your balance on the fal.ai dashboard." if env("FAL_KEY") else "No FAL_KEY: only free styles.")
    add("text", "Captions and scripts (LLM)", "ok" if env("GEMINI_API_KEY") or env("OPENAI_API_KEY") else "warn",
        "Gemini / OpenAI key set." if env("GEMINI_API_KEY") or env("OPENAI_API_KEY") else "No key: offline captions only.")
    try:
        from video.voiceover import check_voiceover_runtime

        ok_vo, why = check_voiceover_runtime()
        add("voice", "Voiceover", "ok" if ok_vo else "warn", "Ready." if ok_vo else (why or "Not configured."))
    except Exception as exc:  # noqa: BLE001
        add("voice", "Voiceover", "warn", str(exc)[:120])
    try:
        from video.safe_zones import detectors_available

        import cv2 as _cv2

        from video_engine import detectors as _det

        ok_det = detectors_available()
        modern = _det.available()
        add("faces", "People and object detection (overlays avoid them)", "ok" if (ok_det and modern) else "warn",
            (f"OpenCV {_cv2.__version__}, YuNet faces + NanoDet objects." if modern else
             f"OpenCV {_cv2.__version__}, basic detectors only: assets/models is missing (git pull).") if ok_det else
            f"OpenCV {_cv2.__version__} has no face detector: pip install \"opencv-python-headless>=4.9,<5\".")
    except Exception:  # noqa: BLE001
        add("faces", "Face detection (titles avoid people)", "warn", "OpenCV not installed: pip install \"opencv-python-headless>=4.9,<5\".")
    if env("PIXABAY_API_KEY") or env("PEXELS_API_KEY"):
        add("stock", "Stock footage (realistic videos)", "ok",
            "Pixabay" + (" + Pexels" if env("PEXELS_API_KEY") else "") + " key set: real moving footage for every scene.")
    else:
        add("stock", "Stock footage (realistic videos)", "warn",
            "No PIXABAY_API_KEY: realistic videos use still images unless the client uploads their own clips.")
    try:
        from video.composer import check_ffmpeg_available

        ff_path, _ = check_ffmpeg_available()
        add("ffmpeg", "Video assembly (FFmpeg)", "ok", f"Found: {ff_path}")
    except Exception as exc:  # noqa: BLE001
        add("ffmpeg", "Video assembly (FFmpeg)", "error", str(exc)[:160] or "FFmpeg not found.")
    add("email", "Email (reminders, alerts)", "ok" if env("SMTP_HOST") else "warn",
        "SMTP configured." if env("SMTP_HOST") else "No SMTP_HOST: in-app notifications only.")
    add("meta", "Facebook / Instagram", "ok" if env("META_APP_ID", "META_APP_SECRET") else "warn",
        "App configured." if env("META_APP_ID", "META_APP_SECRET") else "META_APP_ID / SECRET missing.")
    add("whatsapp", "WhatsApp OTP", "ok" if env("WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_ACCESS_TOKEN") else "warn",
        "Configured." if env("WHATSAPP_PHONE_NUMBER_ID", "WHATSAPP_ACCESS_TOKEN") else "Not configured.")
    add("tiktok", "TikTok", "ok" if env("TIKTOK_CLIENT_KEY", "TIKTOK_CLIENT_SECRET") else "warn",
        f"Configured ({os.getenv('TIKTOK_ENV', 'sandbox')})." if env("TIKTOK_CLIENT_KEY") else "Not configured.")
    add("linkedin", "LinkedIn", "ok" if env("LINKEDIN_CLIENT_ID", "LINKEDIN_CLIENT_SECRET") else "warn",
        "Configured." if env("LINKEDIN_CLIENT_ID") else "Not configured.")
    add("x", "X (Twitter)", "ok" if env("X_CLIENT_ID", "X_CLIENT_SECRET") else "warn",
        "Configured." if env("X_CLIENT_ID") else "Not configured.")
    try:
        s = credits.get_settings()
        with db.session() as conn:
            spent = credits.platform_spend_this_month(conn)
        cap = float(s["monthly_budget_usd"])
        state = "ok" if cap <= 0 or spent < cap * 0.8 else ("warn" if spent < cap else "error")
        add("budget", "Monthly AI budget", state,
            f"${spent:.2f} used" + (f" of ${cap:.2f}" if cap > 0 else " (no cap set)") + " this month.")
    except Exception as exc:  # noqa: BLE001
        add("budget", "Monthly AI budget", "warn", str(exc)[:120])
    summary = {k: sum(1 for c in checks if c["state"] == k) for k in ("ok", "warn", "error")}
    return {"ok": True, "checks": checks, "summary": summary}


# ------------------------------------------------------------------------------------- costs and readiness


@router.get("/api/admin/costs")
def admin_costs(admin: dict[str, Any] = Depends(require_super_admin)):
    """A-01: provider cost, client charges, refunds and limits per client this month, plus channel readiness.
    Shows names and figures only, never client content."""
    from services import channel_readiness, cost_book

    report = cost_book.admin_report()
    readiness = []
    for c in db.list_all_companies():
        if int(c.get("is_admin") or 0):
            continue
        try:
            states = channel_readiness.for_company(int(c["id"]))
        except Exception:  # noqa: BLE001
            states = []
        connected = [s for s in states if s["connected"]]
        if not connected:
            continue
        readiness.append({"company_id": int(c["id"]), "company_name": c.get("company_name"),
                          "channels": [{k: s[k] for k in ("label", "state", "method", "account_name",
                                                           "account_matches", "platform_review")} for s in connected]})
    # F-16: sign-in return addresses and Instagram media links must use the permanent domain, not a tunnel.
    domain_warning = ""
    try:
        from video.social import service as social_service

        base = social_service.active_media_url_source().get("base_url") or ""
        if "ngrok" in base or "trycloudflare" in base or base.startswith("http://"):
            domain_warning = (f"Media and sign-in links use a temporary address ({base}). Set PUBLIC_MEDIA_BASE_URL to "
                              "the permanent https domain and update each platform's return address, then reconnect.")
    except Exception:  # noqa: BLE001
        pass
    return {"ok": True, **report, "readiness": readiness, "domain_warning": domain_warning}


class CostLimitPayload(BaseModel):
    limit_usd: float = 0.0


@router.put("/api/admin/clients/{company_id}/cost-limit")
def admin_cost_limit(company_id: int, payload: CostLimitPayload, request: Request,
                     admin: dict[str, Any] = Depends(require_super_admin)):
    if payload.limit_usd < 0:
        return _bad(ValueError("The limit cannot be negative."))
    before = db.get_company(company_id) or {}
    with db.session() as conn:
        conn.execute("UPDATE companies SET monthly_cost_limit_usd = ? WHERE id = ?",
                     (float(payload.limit_usd) or None, int(company_id)))
    db.insert_admin_audit_log(actor_admin_id=int(admin["id"]), action="client_cost_limit",
                              target_company_id=int(company_id), before={"limit": before.get("monthly_cost_limit_usd")},
                              after={"company_id": company_id, "limit": payload.limit_usd},
                              ip_address=_client_ip(request))
    return {"ok": True, "message": "Monthly limit saved." if payload.limit_usd else "Limit removed."}
