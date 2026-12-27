"""Licensing, approvals, notifications, confidential-data access and two-factor endpoints."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel

import db
from routers.admin_router import _client_ip, require_admin
from services import governance as gov

logger = logging.getLogger("postroom.governance")
router = APIRouter()


# ------------------------------------------------------------------------------------------- auth helpers


def _client_company(request: Request) -> dict[str, Any]:
    """The signed-in client company (also while a super admin is working as that client)."""
    cid = request.session.get("company_id")
    if not cid:
        raise HTTPException(status_code=401, detail="Sign in again.")
    company = db.get_company(int(cid))
    if not company:
        raise HTTPException(status_code=401, detail="Sign in again.")
    return company


def _subject(request: Request) -> tuple[str, int, str]:
    """Who is signed in, for two-factor: (subject_type, id, label)."""
    if request.session.get("impersonator_id"):
        raise HTTPException(status_code=403, detail="Two-factor settings can't be changed while working as a client.")
    uid = request.session.get("user_id")
    if uid:
        u = db.get_user_by_id(int(uid))
        if u:
            return "user", int(uid), str(u.get("email") or "staff")
    cid = request.session.get("company_id")
    if cid:
        c = db.get_company(int(cid))
        if c:
            return "company", int(cid), str(c.get("email") or c.get("username") or "client")
    raise HTTPException(status_code=401, detail="Sign in again.")


def _is_super(admin: dict[str, Any]) -> bool:
    return int(admin.get("is_super_admin") or 0) == 1


# ------------------------------------------------------------------------------------------- catalogue


def _catalog() -> dict[str, Any]:
    tiers = [
        {"id": int(p["id"]), "code": p["code"], "label": gov.tier_label(p["code"]), "max_platforms": int(p["max_platforms"]),
         "allow_paid_ai": bool(p["allow_paid_ai"]), "is_active": bool(p["is_active"])}
        for p in db.list_packages(include_inactive=False)
    ]
    periods = [{"code": k, "label": v["label"], "days": v["days"]} for k, v in gov.BILLING_PERIODS.items()]
    return {"tiers": tiers, "periods": periods}


@router.get("/api/plans/catalog")
def plans_catalog():
    return {"ok": True, **_catalog()}


# ------------------------------------------------------------------------------------------- client: plan


class PlanRequestPayload(BaseModel):
    tier: str
    period: str
    note: str = ""


@router.get("/api/me/license")
def me_license(request: Request):
    company = _client_company(request)
    cid = int(company["id"])
    pending = gov.list_plan_requests(status="pending", company_id=cid)
    return {"ok": True, "license": gov.license_summary(cid), "pending_request": pending[0] if pending else None,
            **_catalog()}


@router.post("/api/me/plan-request")
def me_plan_request(request: Request, payload: PlanRequestPayload):
    company = _client_company(request)
    try:
        rid = gov.create_plan_request(int(company["id"]), payload.tier, payload.period, payload.note)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "request_id": rid, "message": "Request sent. We will confirm your plan shortly."}


# ------------------------------------------------------------------------------------------- client: inbox


class ReadPayload(BaseModel):
    ids: list[int] = []


class DecisionPayload(BaseModel):
    approve: bool
    note: str = ""
    hours: int = 24


@router.get("/api/notifications")
def my_notifications(request: Request):
    company = _client_company(request)
    cid = int(company["id"])
    return {
        "ok": True,
        "notifications": gov.list_client_notifications(cid),
        "unread": gov.unread_client_count(cid),
        "approvals": gov.list_content_approvals(company_id=cid),
        "data_access": gov.list_data_access_requests(cid),
        "change_requests": _change_requests(cid),
    }


def _change_requests(cid: int) -> list[dict[str, Any]]:
    try:
        from services import credits

        return credits.list_change_requests(cid)
    except Exception:
        return []


@router.get("/api/notifications/unread-count")
def my_unread_count(request: Request):
    cid = request.session.get("company_id")
    if not cid:
        return {"ok": True, "unread": 0, "pending_approvals": 0}
    pending = len(gov.list_content_approvals(company_id=int(cid), status="pending"))
    pending += len([r for r in _change_requests(int(cid)) if r.get("status") == "pending"])
    return {"ok": True, "unread": gov.unread_client_count(int(cid)), "pending_approvals": pending}


@router.post("/api/notifications/read")
def my_notifications_read(request: Request, payload: ReadPayload):
    company = _client_company(request)
    gov.mark_client_notifications_read(int(company["id"]), payload.ids or None)
    return {"ok": True}


def _publish_approved(item: dict[str, Any]) -> dict[str, Any]:
    """Publish an approved post with the existing publishing services (images and videos)."""
    from video.social import service as social_service

    cid = int(item["company_id"])
    platforms = [str(p) for p in item.get("platforms") or []]
    if not platforms:
        return {"ok": True, "message": "Approved (no platform selected, nothing published)."}
    if item["item_type"] == "draft":
        import main as _main

        draft = db.get_draft(int(item["item_id"]), cid)
        if not draft:
            return {"ok": False, "message": "The post no longer exists."}
        image_bytes = _main._load_draft_image_bytes(draft)
        public_url = social_service.signed_public_image_url(int(item["item_id"]), cid) if image_bytes else None
        others = [p for p in platforms if not p.startswith("linkedin")]
        out: dict[str, Any] = {"ok": False, "results": []}
        if others:
            res = social_service.publish_post_to_platforms(company_id=cid, platforms=others,
                                                           caption=item.get("caption") or draft.get("caption") or "",
                                                           image_bytes=image_bytes, public_image_url=public_url)
            out["results"] += res.get("results", [])
        out["ok"] = any(r.get("ok") for r in out["results"]) if out["results"] else False
        if any(p.startswith("linkedin") for p in platforms):
            out["results"].append({"platform": "linkedin", "ok": False,
                                   "message": "Open the post in Create > LinkedIn to publish it to LinkedIn."})
        return out
    results = social_service.publish_video_to_platforms(
        company_id=cid, job_id=int(item["item_id"]), platforms=platforms, caption=item.get("caption") or "",
        public_video_url=social_service.signed_public_video_url(int(item["item_id"]), cid),
        idempotency_key=f"approval-{item['id']}",
    )
    return {"ok": any(str(r.get("status") or "").upper() in ("PUBLISHED", "PUBLISHING", "SUCCEEDED") for r in results),
            "results": results}


@router.post("/api/approvals/{approval_id}/decide")
def decide_approval(approval_id: int, request: Request, payload: DecisionPayload):
    company = _client_company(request)
    if request.session.get("impersonator_id"):
        return JSONResponse({"ok": False, "message": "Only the client can approve their own posts."}, status_code=403)
    try:
        res = gov.decide_content_approval(approval_id, company_id=int(company["id"]), approve=payload.approve,
                                          note=payload.note, publish_fn=_publish_approved if payload.approve else None)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return res


@router.post("/api/data-access/{request_id}/decide")
def decide_data_access(request_id: int, request: Request, payload: DecisionPayload):
    company = _client_company(request)
    if request.session.get("impersonator_id"):
        return JSONResponse({"ok": False, "message": "Only the client can answer this request."}, status_code=403)
    try:
        return gov.decide_data_access(request_id, company_id=int(company["id"]), approve=payload.approve,
                                      hours=payload.hours)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)


class ApprovalRequestPayload(BaseModel):
    item_type: str  # "draft" | "video_job"
    item_id: int
    platforms: list[str] = []
    caption: str = ""


@router.post("/api/approvals/request")
def request_approval_as_admin(request: Request, payload: ApprovalRequestPayload):
    """A super admin working as a client sends prepared content to that client for approval."""
    if not request.session.get("impersonator_id"):
        return JSONResponse({"ok": False, "message": "Only the Postroom team can send posts for approval."}, status_code=403)
    company = _client_company(request)
    admin = {"id": int(request.session["impersonator_id"]),
             "name": str(request.session.get("impersonator_email") or "") or "Postroom team"}
    try:
        aid = gov.request_content_approval(company_id=int(company["id"]), admin=admin, item_type=payload.item_type,
                                           item_id=payload.item_id, platforms=payload.platforms, caption=payload.caption)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "approval_id": aid, "message": f"Sent to {company.get('company_name')} for approval."}


# ------------------------------------------------------------------------------------------- two-factor


@router.get("/api/security/2fa")
def tf_status(request: Request):
    st, sid, _ = _subject(request)
    return {"ok": True, **gov.two_factor_status(st, sid)}


class PasswordPayload(BaseModel):
    password: str = ""


class CodePayload(BaseModel):
    code: str = ""
    password: str = ""


def _password_ok(request: Request, st: str, sid: int, password: str) -> JSONResponse | None:
    """Re-check the account password before 2FA changes. Returns an error response, or None when correct.
    Five wrong tries lock 2FA changes for 10 minutes for this session."""
    import time as _time

    import bcrypt

    now = _time.time()
    fails = [t for t in (request.session.get("tf_pw_fails") or []) if now - float(t) < 600]
    if len(fails) >= 5:
        return JSONResponse({"ok": False, "message": "Too many wrong passwords. Try again in 10 minutes."}, status_code=429)
    table = "users" if st == "user" else "companies"
    with db.session() as conn:
        row = conn.execute(f"SELECT password_hash FROM {table} WHERE id = ?", (int(sid),)).fetchone()
    hashed = str((row["password_hash"] if row else "") or "")
    ok = False
    if password and hashed:
        try:
            ok = bcrypt.checkpw(password.encode(), hashed.encode())
        except ValueError:
            ok = False
    if not ok:
        fails.append(now)
        request.session["tf_pw_fails"] = fails
        return JSONResponse({"ok": False, "message": "That password is not right."}, status_code=400)
    request.session["tf_pw_fails"] = []
    request.session["tf_pw_ok_at"] = now
    return None


@router.post("/api/security/2fa/setup")
def tf_setup(request: Request, payload: PasswordPayload):
    st, sid, label = _subject(request)
    if gov.two_factor_enabled(st, sid):
        return JSONResponse({"ok": False, "message": "Two-factor is already on. Turn it off first to reset it."}, status_code=400)
    err = _password_ok(request, st, sid, payload.password)
    if err is not None:
        return err
    return {"ok": True, **gov.start_two_factor_setup(st, sid, label)}


@router.post("/api/security/2fa/confirm")
def tf_confirm(request: Request, payload: CodePayload):
    import time as _time

    st, sid, _ = _subject(request)
    if _time.time() - float(request.session.get("tf_pw_ok_at") or 0) > 900:
        return JSONResponse({"ok": False, "message": "Start again and enter your password."}, status_code=400)
    try:
        codes = gov.confirm_two_factor_setup(st, sid, payload.code)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "backup_codes": codes, "message": "Two-factor authentication is on."}


@router.post("/api/security/2fa/disable")
def tf_disable(request: Request, payload: CodePayload):
    st, sid, _ = _subject(request)
    err = _password_ok(request, st, sid, payload.password)
    if err is not None:
        return err
    if gov.two_factor_enabled(st, sid) and not gov.verify_two_factor(st, sid, payload.code):
        return JSONResponse({"ok": False, "message": "Enter a valid code to turn two-factor off."}, status_code=400)
    gov.disable_two_factor(st, sid)
    return {"ok": True, "message": "Two-factor authentication is off."}


# ------------------------------------------------------------------------------------------- admin


class LicensePayload(BaseModel):
    package_id: int
    billing_period: str = "quarterly"
    starts_at: str | None = None
    expires_at: str | None = None
    note: str = ""


class PlanDecisionPayload(BaseModel):
    approve: bool
    starts_at: str | None = None
    expires_at: str | None = None
    note: str = ""


class AccessRequestPayload(BaseModel):
    reason: str = ""


@router.get("/api/admin/catalog")
def admin_catalog(admin: dict[str, Any] = Depends(require_admin)):
    return {"ok": True, **_catalog()}


@router.get("/api/admin/licenses")
def admin_licenses(admin: dict[str, Any] = Depends(require_admin)):
    return {"ok": True, "licenses": gov.list_licenses()}


@router.post("/api/admin/licenses/{company_id}")
def admin_set_license(company_id: int, payload: LicensePayload, request: Request,
                      admin: dict[str, Any] = Depends(require_admin)):
    if not db.get_company(company_id):
        raise HTTPException(status_code=404, detail="Client not found.")
    before = gov.license_summary(company_id)
    try:
        lic = gov.set_license(company_id=company_id, package_id=payload.package_id, billing_period=payload.billing_period,
                              starts_at=payload.starts_at, expires_at=payload.expires_at,
                              admin_id=int(admin.get("user_id") or admin.get("id") or 0), note=payload.note)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    db.insert_admin_audit_log(actor_admin_id=int(admin.get("id") or 0), target_company_id=company_id, action="set_license",
                              before=before, after=lic, ip_address=_client_ip(request))
    return {"ok": True, "license": lic}


@router.get("/api/admin/plan-requests")
def admin_plan_requests(status: str = "pending", admin: dict[str, Any] = Depends(require_admin)):
    return {"ok": True, "requests": gov.list_plan_requests(status=status or None)}


@router.post("/api/admin/plan-requests/{request_id}/decide")
def admin_decide_plan(request_id: int, payload: PlanDecisionPayload, request: Request,
                      admin: dict[str, Any] = Depends(require_admin)):
    try:
        res = gov.decide_plan_request(request_id, approve=payload.approve,
                                      admin_id=int(admin.get("user_id") or admin.get("id") or 0),
                                      starts_at=payload.starts_at, expires_at=payload.expires_at, note=payload.note)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    db.insert_admin_audit_log(actor_admin_id=int(admin.get("id") or 0), target_company_id=None,
                              action="plan_request_" + ("approved" if payload.approve else "rejected"),
                              before={"request_id": request_id}, after=res, ip_address=_client_ip(request))
    return res


def _client_rows() -> list[dict[str, Any]]:
    out = []
    for c in db.list_all_companies():
        if str(c.get("account_type") or "") == "super_admin_workspace" or int(c.get("is_super_admin") or 0) == 1:
            continue
        lic = gov.license_summary(int(c["id"]))
        out.append({"id": int(c["id"]), "company_name": c.get("company_name"), "email": c.get("email"),
                    "approval_status": c.get("approval_status"), "tier_label": lic["tier_label"],
                    "license_status": lic["status"], "days_remaining": lic["days_remaining"]})
    return out


@router.get("/api/admin/clients")
def admin_clients(admin: dict[str, Any] = Depends(require_admin)):
    return {"ok": True, "clients": _client_rows()}


@router.get("/api/admin/clients/{company_id}/overview")
def admin_client_overview(company_id: int, admin: dict[str, Any] = Depends(require_admin)):
    c = db.get_company(company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Client not found.")
    profile = {k: c.get(k) for k in ("id", "company_name", "email", "username", "contact_number", "account_type",
                                     "website", "what_they_do", "audience", "offer", "voice", "brand_colors",
                                     "approval_status", "created_at", "free_generation_enabled")}
    with db.session() as conn:
        drafts = [dict(r) for r in conn.execute(
            "SELECT id, caption, created_at, approved, linkedin_post_id, image_format FROM drafts WHERE company_id = ? "
            "ORDER BY id DESC", (company_id,)).fetchall()][:30]
        videos = [dict(r) for r in conn.execute(
            "SELECT id, status, model, prompt, created_at, actual_cost_usd, estimated_cost_usd FROM video_jobs "
            "WHERE company_id = ? ORDER BY id DESC", (company_id,)).fetchall()][:30]
        try:
            pubs = [dict(r) for r in conn.execute(
                "SELECT platform, status, external_url, error_message, published_at FROM publications "
                "WHERE company_id = ? ORDER BY id DESC", (company_id,)).fetchall()][:30]
        except Exception:  # noqa: BLE001
            pubs = []
    published = [d for d in drafts if d.get("linkedin_post_id")]
    access = gov.data_access_state(company_id)
    confidential: dict[str, Any] | None = None
    if _is_super(admin) and access.get("granted"):
        from video.social import oauth as social_oauth

        confidential = {
            "connected_accounts": [{k: card.get(k) for k in ("label", "status", "account_name", "expires_at")}
                                   for card in social_oauth.account_cards(company_id)],
            "unpublished_drafts": [{"id": d["id"], "caption": d.get("caption")} for d in drafts if not d.get("linkedin_post_id")][:15],
        }
    for d in drafts:
        d["caption"] = (d.get("caption") or "")[:220] if access.get("granted") or d.get("linkedin_post_id") else "(hidden until the client grants access)"
    for v in videos:
        v["prompt"] = (v.get("prompt") or "")[:160] if access.get("granted") else "(hidden until the client grants access)"
    spend = sum(float(v.get("actual_cost_usd") or v.get("estimated_cost_usd") or 0) for v in videos)
    return {
        "ok": True,
        "profile": profile,
        "license": gov.license_summary(company_id),
        "stats": {"posts": len(drafts), "published_posts": len(published), "videos": len(videos),
                  "completed_videos": sum(1 for v in videos if v.get("status") == "completed"),
                  "publications": len(pubs), "ai_spend_usd": round(spend, 2)},
        "drafts": drafts,
        "videos": videos,
        "publications": pubs,
        "approvals": gov.list_content_approvals(company_id=company_id)[:30],
        "plan_requests": gov.list_plan_requests(status=None, company_id=company_id)[:10],
        "data_access": access,
        "confidential": confidential,
    }


@router.post("/api/admin/clients/{company_id}/data-access")
def admin_request_access(company_id: int, payload: AccessRequestPayload, request: Request,
                         admin: dict[str, Any] = Depends(require_admin)):
    if not db.get_company(company_id):
        raise HTTPException(status_code=404, detail="Client not found.")
    rid = gov.request_data_access(company_id=company_id, admin={"id": admin.get("user_id") or admin.get("id"),
                                                                "name": admin.get("company_name") or admin.get("email")},
                                  reason=payload.reason)
    db.insert_admin_audit_log(actor_admin_id=int(admin.get("id") or 0), target_company_id=company_id,
                              action="data_access_requested", before={}, after={"request_id": rid, "reason": payload.reason},
                              ip_address=_client_ip(request))
    return {"ok": True, "request_id": rid, "message": "Request sent. The client will see it in their notifications."}


@router.get("/api/admin/approvals")
def admin_approvals(status: str = "", admin: dict[str, Any] = Depends(require_admin)):
    return {"ok": True, "approvals": gov.list_content_approvals(status=status or None)[:100]}


# ------------------------------------------------------------------------------------------- admin inbox


_EVENT_LINKS = {
    "plan_request": "/admin#approvals",
    "new_registration": "/admin#approvals",
    "registration": "/admin#approvals",
    "license_expiring": "/admin#licenses",
    "license_expired": "/admin#licenses",
}


def _admin_event_meta(kind: str) -> dict[str, str]:
    k = str(kind or "")
    if k.startswith("license"):
        return {"group": "licenses", "label": "License", "link": "/admin#licenses"}
    if k.startswith("content_"):
        return {"group": "content", "label": "Client decision", "link": "/admin#approvals"}
    if k.startswith("data_access"):
        return {"group": "access", "label": "Data access", "link": "/admin#clients"}
    if k.startswith("credit") or k == "ai_budget":
        return {"group": "credits", "label": "AI credits", "link": "/admin#credits"}
    if k.startswith("change_"):
        return {"group": "access", "label": "Account change", "link": "/admin#clients"}
    if k in ("plan_request",):
        return {"group": "approvals", "label": "Plan request", "link": "/admin#approvals"}
    if "regist" in k or "signup" in k:
        return {"group": "approvals", "label": "New account", "link": "/admin#approvals"}
    return {"group": "other", "label": "Update", "link": _EVENT_LINKS.get(k, "/admin")}


@router.get("/api/admin/inbox")
def admin_inbox(request: Request, admin: dict[str, Any] = Depends(require_admin)):
    rows = db.list_admin_notifications(unread_only=False, limit=150)
    # Context per client so the bell popup can show details and act in place (no page change).
    ctx: dict[int, dict[str, Any]] = {}
    pending_plans = {int(r["company_id"]): r for r in gov.list_plan_requests(status="pending")}
    from services import credits

    pending_credit = {int(r["company_id"]): r for r in credits.list_requests(status="pending")}
    for cid in {int(r["company_id"]) for r in rows}:
        c = db.get_company(cid) or {}
        lic = gov.license_summary(cid)
        pr = pending_plans.get(cid)
        ctx[cid] = {
            "approval_status": c.get("approval_status"),
            "license": {k: lic.get(k) for k in ("has_license", "status", "tier", "tier_label", "period", "period_label",
                                                 "starts_at", "expires_at", "days_remaining", "total_days")},
            "plan_request": (
                {"id": pr["id"], "tier_label": pr.get("tier_label"), "period_label": pr.get("period_label")} if pr else None
            ),
            "credit_request": (
                {"id": pending_credit[cid]["id"], "amount": pending_credit[cid]["amount"], "note": pending_credit[cid]["note"]}
                if cid in pending_credit else None
            ),
            "credits": {k: v for k, v in credits.wallet(cid).items() if k in ("available", "plan_allowance", "exempt")},
        }
    items = [{**r, **_admin_event_meta(r.get("event_type")), "context": ctx.get(int(r["company_id"]), {})} for r in rows]
    return {"ok": True, "items": items, "unread": sum(1 for r in rows if not int(r.get("is_read") or 0)),
            "catalog": _catalog()}


@router.get("/api/admin/inbox/unread-count")
def admin_inbox_count(request: Request, admin: dict[str, Any] = Depends(require_admin)):
    with db.session() as conn:
        row = conn.execute("SELECT COUNT(*) AS n FROM admin_notifications WHERE is_read = 0").fetchone()
    pending_plans = len(gov.list_plan_requests(status="pending"))
    return {"ok": True, "unread": int(row["n"] if row else 0), "pending_plan_requests": pending_plans}


class InboxReadPayload(BaseModel):
    ids: list[int] = []


@router.post("/api/admin/inbox/read")
def admin_inbox_read(payload: InboxReadPayload, admin: dict[str, Any] = Depends(require_admin)):
    if payload.ids:
        for nid in payload.ids[:500]:
            db.mark_admin_notification_read(int(nid), int(admin["id"]))
    else:
        with db.session() as conn:
            conn.execute("UPDATE admin_notifications SET is_read = 1, resolved_by = ?, resolved_at = ? WHERE is_read = 0",
                         (int(admin["id"]), gov._now()))
    return {"ok": True}


@router.get("/api/admin/licenses/expiring")
def admin_expiring(days: int = 30, admin: dict[str, Any] = Depends(require_admin)):
    from services import license_reminders as rem

    return {"ok": True, "items": rem.expiring_soon(max(1, min(400, int(days)))),
            "schedule": rem.SCHEDULE, "email_configured": bool(rem.os.getenv("SMTP_HOST", "").strip())}


@router.post("/api/admin/license-reminders/run")
def admin_run_reminders(admin: dict[str, Any] = Depends(require_admin)):
    from services import credits
    from services import license_reminders as rem

    out = rem.run_once()
    out["credits"] = credits.sweep()
    return out
