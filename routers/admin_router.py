"""Admin Console API router (/api/admin/*) with strict RBAC and immutable audit logging."""

from __future__ import annotations

from typing import Any

import bcrypt
from fastapi import APIRouter, Depends, File, HTTPException, Request, UploadFile
from pydantic import BaseModel
import logging

logger = logging.getLogger("postroom.admin")

import db
from services.entitlements import get_subscription_summary
from services.usage_tracker import list_recent_usage

router = APIRouter(prefix="/api/admin", tags=["admin"])


_INTERNAL_WORKSPACE_EMAILS = frozenset({
    "superadmin-workspace@balanciatech.com",
    "roohulamin@balanciatech.com",
})


def _is_genuine_client(company_row: dict[str, Any] | None) -> bool:
    if not company_row:
        return False
    if bool(company_row.get("is_internal")):
        return False
    if str(company_row.get("account_type") or "").strip().lower() == "super_admin_workspace":
        return False
    if str(company_row.get("email") or "").strip().lower() in _INTERNAL_WORKSPACE_EMAILS:
        return False
    return True


def _client_ip(request: Request) -> str:
    fwd = request.headers.get("x-forwarded-for", "").split(",")[0].strip()
    return fwd or (request.client.host if request.client else "")


def _is_platform_company(company_id: Any) -> bool:
    """The platform's own workspace (the super admin's company), as opposed to a client company."""
    try:
        c = db.get_company(int(company_id)) if company_id else None
    except (TypeError, ValueError):
        return False
    return bool(c) and (int(c.get("is_admin") or 0) == 1 or int(c.get("is_super_admin") or 0) == 1)


def require_admin(request: Request) -> dict[str, Any]:
    """Platform staff only: the super admin, or an admin user of the platform's own workspace. A client company's
    own "company_admin" is NOT a platform admin (it may only manage its own team, see require_team_admin)."""
    admin = require_team_admin(request)
    if int(admin.get("is_super_admin") or 0) == 1:
        return admin
    if str(admin.get("role") or "") == "company_admin" and not _is_platform_company(admin.get("id")):
        raise HTTPException(status_code=403, detail="Administrator permission required.")
    return admin


def require_team_admin(request: Request) -> dict[str, Any]:
    """Platform staff, or a client company's own company_admin (team management of their own company only)."""
    cid = request.session.get("company_id") if hasattr(request, "session") else None
    uid = request.session.get("user_id") if hasattr(request, "session") else None
    if not cid and uid:
        u = db.get_user_by_id(int(uid))
        if not u or not u.get("is_active", 1):
            raise HTTPException(status_code=401, detail="Authentication required.")
        if u.get("must_change_password"):
            raise HTTPException(status_code=403, detail={"code": "MUST_CHANGE_PASSWORD", "message": "You must change your temporary password before continuing."})
        role = str(u.get("role") or "member").lower()
        if role not in ("company_admin", "super_admin"):
            raise HTTPException(status_code=403, detail="Administrator permission required.")
        return {
            "id": int(u.get("company_id") or 0) or int(u["id"]),
            "user_id": int(u["id"]),
            "email": u["email"],
            "company_name": u.get("name") or "Platform Super Admin",
            "is_admin": 1,
            "is_super_admin": 1 if role == "super_admin" else 0,
            "role": role,
        }
    user_obj: dict[str, Any] | None = None
    if uid:
        u = db.get_user_by_id(int(uid))
        if not u or not u.get("is_active", 1):
            raise HTTPException(status_code=401, detail="Authentication required.")
        if u.get("must_change_password"):
            raise HTTPException(status_code=403, detail={"code": "MUST_CHANGE_PASSWORD", "message": "You must change your temporary password before continuing."})
        role = str(u.get("role") or "member").lower()
        if role not in ("company_admin", "super_admin"):
            raise HTTPException(status_code=403, detail="Administrator permission required.")
        user_obj = u
    if not cid:
        raise HTTPException(status_code=401, detail="Authentication required.")
    company = db.get_company(int(cid))
    if not company:
        raise HTTPException(status_code=401, detail="Authentication required.")
    if user_obj is not None:
        role = str(user_obj.get("role") or "member").lower()
        merged = dict(company)
        merged["user_id"] = int(user_obj["id"])
        merged["email"] = user_obj["email"]
        merged["role"] = role
        merged["is_admin"] = 1
        merged["is_super_admin"] = 1 if role == "super_admin" else int(company.get("is_super_admin") or 0)
        return merged
    if int(company.get("is_admin") or 0) != 1 and int(company.get("is_super_admin") or 0) != 1:
        raise HTTPException(status_code=403, detail="Administrator permission required.")
    return company


def require_super_admin(request: Request) -> dict[str, Any]:
    company = require_admin(request)
    if int(company.get("is_super_admin") or 0) != 1:
        raise HTTPException(status_code=403, detail="Super Administrator permission required.")
    return company


class AdminRolePayload(BaseModel):
    is_admin: bool


class AdminCreateUserPayload(BaseModel):
    email: str
    password: str
    company_name: str
    username: str = ""
    contact_number: str = ""
    account_type: str = "company"
    what_they_do: str = ""
    audience: str = ""
    offer: str = ""
    proof: str = ""
    voice: str = "Professional"
    brand_colors: str = "#0B2436"
    website: str = ""
    is_admin: bool = False
    free_generation_enabled: bool = False
    package_id: int | None = None


class AdminUpdateUserPayload(BaseModel):
    company_name: str | None = None
    username: str | None = None
    contact_number: str | None = None
    account_type: str | None = None
    what_they_do: str | None = None
    audience: str | None = None
    offer: str | None = None
    proof: str | None = None
    voice: str | None = None
    brand_colors: str | None = None
    website: str | None = None
    is_admin: bool | None = None


class AdminStatusPayload(BaseModel):
    reason: str = ""


class AdminFreeGenPayload(BaseModel):
    enabled: bool


class AdminSubscriptionPayload(BaseModel):
    package_id: int
    duration_days: int | None = None
    note: str = ""


class AdminPackagePayload(BaseModel):
    code: str
    name: str
    max_platforms: int = 1
    duration_days: int = 30
    allow_free_generation: bool = True
    allow_paid_ai: bool = False
    is_active: bool = True
    monthly_credits: int | None = None  # AI credits granted every month on this plan


def _enrich_user(c: dict[str, Any]) -> dict[str, Any]:
    sub = get_subscription_summary(int(c["id"]))
    logo = db.get_active_brand_asset(int(c["id"]), "logo")
    out = dict(c)
    out["subscription"] = sub
    out["has_logo"] = bool(logo)
    return out


@router.get("/overview")
def admin_overview(admin: dict[str, Any] = Depends(require_admin)):
    users = [u for u in db.list_all_companies() if _is_genuine_client(u)]
    enriched = [_enrich_user(u) for u in users]
    pending = sum(1 for u in enriched if u.get("approval_status") == "pending_approval")
    suspended = sum(1 for u in enriched if u.get("approval_status") == "suspended")
    active_subs = sum(1 for u in enriched if u["subscription"]["status"] == "active")
    expiring_soon = sum(
        1 for u in enriched
        if u["subscription"]["status"] == "active" and u["subscription"]["days_remaining"] <= 7
    )
    notifs = db.list_admin_notifications(unread_only=True, limit=25)
    return {
        "total_users": len(enriched),
        "pending_approvals": pending,
        "suspended_users": suspended,
        "active_subscriptions": active_subs,
        "expiring_soon": expiring_soon,
        "unread_notifications": len(notifs),
        "notifications": notifs,
        **_superadmin_extra_stats(),
    }


def _superadmin_extra_stats() -> dict[str, Any]:
    try:
        all_users = db.list_users_for_company(None)
        active_u = sum(1 for u in all_users if bool(u.get("is_active", 1)))
        inactive_u = len(all_users) - active_u
        with db.session() as conn:
            total_ci = conn.execute("SELECT COUNT(*) FROM content_items").fetchone()[0]
            total_dr = conn.execute("SELECT COUNT(*) FROM drafts").fetchone()[0]
            total_vj = conn.execute("SELECT COUNT(*) FROM video_jobs").fetchone()[0]
        return {
            "rbac_total_users": len(all_users),
            "rbac_active_users": active_u,
            "rbac_inactive_users": inactive_u,
            "total_content": int(total_ci) + int(total_dr) + int(total_vj),
            "recent_rbac_users": all_users[:10],
            "recent_activity": db.list_audit_logs(limit=20),
        }
    except Exception:
        return {}


@router.get("/users")
def admin_list_users(admin: dict[str, Any] = Depends(require_admin)):
    return {"users": [_enrich_user(u) for u in db.list_all_companies() if _is_genuine_client(u)]}


@router.post("/users")
def admin_create_user(payload: AdminCreateUserPayload, request: Request, admin: dict[str, Any] = Depends(require_admin)):
    email = payload.email.strip().lower()
    if not email or "@" not in email:
        raise HTTPException(status_code=400, detail="Valid email is required.")
    if db.get_company_by_email(email):
        raise HTTPException(status_code=409, detail="Email is already registered.")
    uname = payload.username.strip().lower() or None
    if uname and db.get_company_by_username(uname):
        raise HTTPException(status_code=409, detail="Username is already taken.")
    pw_bytes = payload.password.encode("utf-8")
    if len(pw_bytes) < 6 or len(pw_bytes) > 72:
        raise HTTPException(status_code=400, detail="Password must be 6-72 bytes.")
    pw_hash = bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode("utf-8")

    created = db.create_company(
        email=email,
        password_hash=pw_hash,
        company_name=payload.company_name.strip() or email.split("@")[0],
        what_they_do=payload.what_they_do.strip(),
        audience=payload.audience.strip(),
        offer=payload.offer.strip(),
        proof=payload.proof.strip(),
        voice=payload.voice.strip() or "Professional",
        brand_colors=payload.brand_colors.strip() or "#0B2436",
        website=payload.website.strip(),
        username=uname,
        contact_number=payload.contact_number.strip(),
        account_type=payload.account_type,
        otp_verified=True,
        approval_status="approved",
        free_generation_enabled=payload.free_generation_enabled,
        created_by_admin_id=int(admin["id"]),
        is_admin=payload.is_admin,
    )
    if payload.package_id is not None:
        db.assign_or_renew_subscription(
            company_id=int(created["id"]),
            package_id=int(payload.package_id),
            admin_id=int(admin["id"]),
            note="Assigned at creation",
        )
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(created["id"]),
        action="create_user",
        after={"email": email, "account_type": created.get("account_type"), "package_id": payload.package_id},
        ip_address=_client_ip(request),
    )
    return {"user": _enrich_user(created)}


@router.patch("/users/{company_id}")
def admin_update_user(
    company_id: int,
    payload: AdminUpdateUserPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_admin),
):
    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="User not found.")
    updates = {k: v for k, v in payload.model_dump().items() if v is not None}
    if int(company_id) == int(admin["id"]) and updates.get("is_admin") is False:
        raise HTTPException(status_code=400, detail="Admin cannot remove their own admin role.")
    if "is_admin" in updates:
        updates["is_admin"] = 1 if updates["is_admin"] else 0
    if "username" in updates and updates["username"]:
        existing = db.get_company_by_username(str(updates["username"]))
        if existing and int(existing["id"]) != int(company_id):
            raise HTTPException(status_code=409, detail="Username is already taken.")
        updates["username"] = str(updates["username"]).strip().lower()
    # Confidential account details (login username, contact number) of a client change only after the client
    # approves: the admin's edit becomes a request the client answers from the bell.
    from services import credits as _credits

    pending_change = None
    if not int(before.get("is_admin") or 0) and int(company_id) != int(admin["id"]):
        conf = {k: updates.pop(k) for k in list(updates) if k in _credits.CONFIDENTIAL_FIELDS
                and str(updates[k] or "") != str(before.get(k) or "")}
        for k in [k for k in list(updates) if k in _credits.CONFIDENTIAL_FIELDS]:
            updates.pop(k)  # unchanged confidential values: nothing to do
        if conf:
            pending_change = _credits.request_change(company_id=int(company_id), admin=admin, changes=conf,
                                                     reason="Account update by your admin")
    after = db.admin_update_company_fields(company_id, updates) if updates else before
    if "brand_colors" in updates or "company_name" in updates:
        try:
            bk = db.get_brand_kit(company_id) or {}
            db.upsert_brand_kit(
                company_id,
                display_name=str(updates.get("company_name") or bk.get("display_name") or (after or before).get("company_name") or ""),
                primary_colour=str(updates.get("brand_colors") or bk.get("primary_colour") or "#0B2436").split(",")[0].strip(),
            )
        except Exception:
            pass
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="update_user",
        before={k: before.get(k) for k in updates},
        after=updates,
        ip_address=_client_ip(request),
    )
    out: dict[str, Any] = {"user": _enrich_user(after or before)}
    if pending_change:
        out["pending_change_request"] = pending_change
        out["message"] = "Saved. Username / contact number changes were sent to the client for approval."
    return out


class AdminSetCompanyPasswordPayload(BaseModel):
    new_password: str = ""
    generate_temporary: bool = False


@router.post("/users/{company_id}/set-password")
def admin_set_company_password(
    company_id: int,
    payload: AdminSetCompanyPasswordPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    """Super Admin: set a specific password or generate a random temporary password for any company account."""
    import secrets
    from services.rbac import invalidate_company_sessions

    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="Company/user not found.")
    if payload.generate_temporary or not payload.new_password.strip():
        raw_pw = secrets.token_urlsafe(12) + "!A1"
    else:
        raw_pw = payload.new_password.strip()
        if len(raw_pw) < 8:
            raise HTTPException(status_code=400, detail="Password must be at least 8 characters.")
    pw_bytes = raw_pw.encode("utf-8")
    if len(pw_bytes) > 72:
        raise HTTPException(status_code=400, detail="Password must be 72 bytes or fewer.")
    pw_hash = bcrypt.hashpw(pw_bytes, bcrypt.gensalt()).decode()
    db.update_company_password(company_id, pw_hash)  # admin_update_company_fields drops password_hash
    invalidate_company_sessions(company_id)
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="superadmin_set_company_password",
        before={"email": before.get("email")},
        after={"generated_temporary": bool(payload.generate_temporary or not payload.new_password.strip())},
        ip_address=_client_ip(request),
    )
    try:
        from services import governance as _gov

        _gov.notify_client(int(company_id), "security", "Your password was reset by your admin",
                           "Your admin set a new password for your account. If you didn't ask for this, contact them.",
                           link="/settings", ref_type="security")
    except Exception:
        pass
    return {
        "ok": True,
        "message": f"Password updated for {before.get('email')}.",
        "temporary_password": raw_pw if (payload.generate_temporary or not payload.new_password.strip()) else None,
    }


@router.post("/users/{company_id}/approve")
def admin_approve_user(company_id: int, request: Request, admin: dict[str, Any] = Depends(require_admin)):
    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="User not found.")
    after = db.set_company_approval(company_id, approval_status="approved", admin_id=int(admin["id"]), reason="")
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="approve_user",
        before={"approval_status": before.get("approval_status")},
        after={"approval_status": "approved"},
        ip_address=_client_ip(request),
    )
    return {"user": _enrich_user(after or before)}


@router.post("/users/{company_id}/reject")
def admin_reject_user(
    company_id: int,
    payload: AdminStatusPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_admin),
):
    if int(company_id) == int(admin["id"]):
        raise HTTPException(status_code=400, detail="Admin cannot reject their own account.")
    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="User not found.")
    after = db.set_company_approval(company_id, approval_status="rejected", admin_id=int(admin["id"]), reason=payload.reason.strip())
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="reject_user",
        before={"approval_status": before.get("approval_status")},
        after={"approval_status": "rejected", "reason": payload.reason.strip()},
        ip_address=_client_ip(request),
    )
    return {"user": _enrich_user(after or before)}


@router.post("/users/{company_id}/suspend")
def admin_suspend_user(
    company_id: int,
    payload: AdminStatusPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_admin),
):
    if int(company_id) == int(admin["id"]):
        raise HTTPException(status_code=400, detail="Admin cannot suspend their own account.")
    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="User not found.")
    if bool(before.get("is_super_admin")) and not bool(admin.get("is_super_admin")):
        raise HTTPException(status_code=403, detail="Only a Super Administrator can modify a Super Administrator.")
    after = db.set_company_approval(company_id, approval_status="suspended", admin_id=int(admin["id"]), reason=payload.reason.strip())
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="suspend_user",
        before={"approval_status": before.get("approval_status")},
        after={"approval_status": "suspended", "reason": payload.reason.strip()},
        ip_address=_client_ip(request),
    )
    return {"user": _enrich_user(after or before)}


@router.post("/users/{company_id}/reactivate")
def admin_reactivate_user(company_id: int, request: Request, admin: dict[str, Any] = Depends(require_admin)):
    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="User not found.")
    after = db.set_company_approval(company_id, approval_status="approved", admin_id=int(admin["id"]), reason="")
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="reactivate_user",
        before={"approval_status": before.get("approval_status")},
        after={"approval_status": "approved"},
        ip_address=_client_ip(request),
    )
    return {"user": _enrich_user(after or before)}


@router.post("/users/{company_id}/free-generation")
def admin_toggle_free_generation(
    company_id: int,
    payload: AdminFreeGenPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_admin),
):
    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="User not found.")
    after = db.set_company_free_generation(company_id, payload.enabled)
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="toggle_free_generation",
        before={"free_generation_enabled": bool(before.get("free_generation_enabled"))},
        after={"free_generation_enabled": payload.enabled},
        ip_address=_client_ip(request),
    )
    return {"user": _enrich_user(after or before)}


@router.post("/users/{company_id}/subscription")
def admin_assign_or_renew_subscription(
    company_id: int,
    payload: AdminSubscriptionPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_admin),
):
    target = db.get_company(company_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    prev = get_subscription_summary(company_id)
    try:
        sub = db.assign_or_renew_subscription(
            company_id=company_id,
            package_id=payload.package_id,
            admin_id=int(admin["id"]),
            duration_days=payload.duration_days,
            note=payload.note.strip(),
        )
    except ValueError as exc:
        raise HTTPException(status_code=404, detail=str(exc)) from exc
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="assign_or_renew_subscription",
        before=prev,
        after={"package_id": payload.package_id, "expires_at": sub.get("expires_at"), "note": payload.note.strip()},
        ip_address=_client_ip(request),
    )
    try:
        from services import credits

        credits.apply_plan(int(company_id), actor_id=int(admin["id"]))
    except Exception:
        pass
    return {"subscription": get_subscription_summary(company_id)}


@router.get("/packages")
def admin_list_packages(admin: dict[str, Any] = Depends(require_admin)):
    return {"packages": db.list_packages(include_inactive=True)}


@router.post("/users/{company_id}/admin-role")
def admin_toggle_admin_role(
    company_id: int,
    payload: AdminRolePayload,
    request: Request,
    super_admin: dict[str, Any] = Depends(require_super_admin),
):
    before = db.get_company(company_id)
    if not before:
        raise HTTPException(status_code=404, detail="User not found.")
    if bool(before.get("is_super_admin")) and not payload.is_admin:
        raise HTTPException(status_code=400, detail="Cannot demote a Super Administrator.")
    after = db.set_company_admin_role(company_id, is_admin_flag=payload.is_admin)
    db.insert_admin_audit_log(
        actor_admin_id=int(super_admin["id"]),
        target_company_id=int(company_id),
        action="update_admin_role",
        before={"is_admin": bool(before.get("is_admin"))},
        after={"is_admin": payload.is_admin},
        ip_address=_client_ip(request),
    )
    return {"user": _enrich_user(after or before)}


@router.post("/packages")
def admin_create_package(payload: AdminPackagePayload, request: Request, admin: dict[str, Any] = Depends(require_super_admin)):
    if db.get_package(code=payload.code):
        raise HTTPException(status_code=409, detail="Package code already exists.")
    pkg = db.create_or_update_package(**payload.model_dump())
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        action="create_package",
        after=pkg,
        ip_address=_client_ip(request),
    )
    return {"package": pkg}


@router.patch("/packages/{package_id}")
def admin_update_package(
    package_id: int,
    payload: AdminPackagePayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    before = db.get_package(package_id)
    if not before:
        raise HTTPException(status_code=404, detail="Package not found.")
    pkg = db.create_or_update_package(package_id=package_id, **payload.model_dump())
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        action="update_package",
        before=before,
        after=pkg,
        ip_address=_client_ip(request),
    )
    return {"package": pkg}


@router.get("/notifications")
def admin_notifications(admin: dict[str, Any] = Depends(require_admin)):
    return {"notifications": db.list_admin_notifications(unread_only=False, limit=100)}


@router.post("/notifications/{notif_id}/read")
def admin_mark_notification_read(notif_id: int, admin: dict[str, Any] = Depends(require_admin)):
    db.mark_admin_notification_read(notif_id, int(admin["id"]))
    return {"ok": True}


@router.get("/audit-logs")
def admin_audit_logs(admin: dict[str, Any] = Depends(require_admin)):
    return {"logs": db.list_admin_audit_logs(limit=150)}


@router.get("/subscription-events")
def admin_subscription_events(company_id: int | None = None, admin: dict[str, Any] = Depends(require_admin)):
    return {"events": db.list_subscription_events(company_id, limit=150)}


@router.get("/usage")
def admin_usage(company_id: int | None = None, admin: dict[str, Any] = Depends(require_admin)):
    return {"events": list_recent_usage(company_id=company_id, limit=150)}


@router.get("/worker/status")
def admin_worker_status(admin: dict[str, Any] = Depends(require_admin)):
    from video import jobs as video_jobs
    return video_jobs.get_worker_queue_counts()


@router.post("/worker/pause")
def admin_worker_pause(request: Request, admin: dict[str, Any] = Depends(require_admin)):
    from video import jobs as video_jobs
    before = video_jobs.get_worker_queue_counts()
    after = video_jobs.set_worker_paused(True, actor=str(admin.get("email") or admin.get("id") or "admin"))
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        action="pause_video_worker",
        before={"paused": before.get("paused")},
        after={"paused": after.get("paused"), "active_count": after.get("active_count")},
        ip_address=_client_ip(request),
    )
    return after


@router.post("/worker/resume")
def admin_worker_resume(request: Request, admin: dict[str, Any] = Depends(require_admin)):
    from video import jobs as video_jobs
    before = video_jobs.get_worker_queue_counts()
    after = video_jobs.set_worker_paused(False, actor=str(admin.get("email") or admin.get("id") or "admin"))
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        action="resume_video_worker",
        before={"paused": before.get("paused")},
        after={"paused": after.get("paused"), "queued_count": after.get("queued_count")},
        ip_address=_client_ip(request),
    )
    return after


@router.get("/rbac/users")
def admin_list_rbac_users(company_id: int | None = None, admin: dict[str, Any] = Depends(require_team_admin)):
    if int(admin.get("is_super_admin") or 0) != 1:
        company_id = int(admin["id"])
    return {"ok": True, "users": db.list_users_for_company(company_id)}


@router.delete("/rbac/users/{user_id}")
def admin_soft_delete_rbac_user(user_id: int, request: Request, admin: dict[str, Any] = Depends(require_team_admin)):
    target = db.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if int(admin.get("is_super_admin") or 0) != 1 and target.get("company_id") != admin.get("id"):
        raise HTTPException(status_code=403, detail="Cannot delete users outside your company.")
    db.soft_delete_user(user_id)
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="soft_delete_user",
        target_type="user",
        target_id=str(user_id),
        company_id=target.get("company_id"),
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    return {"ok": True, "deleted_id": user_id}


@router.post("/rbac/users/{user_id}/reset-password")
def admin_reset_rbac_user_password(user_id: int, request: Request, admin: dict[str, Any] = Depends(require_team_admin)):
    import secrets
    from services.rbac import hash_password, invalidate_company_sessions

    target = db.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if int(admin.get("is_super_admin") or 0) != 1 and target.get("company_id") != admin.get("id"):
        raise HTTPException(status_code=403, detail="Cannot reset passwords outside your company.")
    temp_pw = secrets.token_urlsafe(10)
    with db.session() as conn:
        conn.execute(
            "UPDATE users SET password_hash = ?, must_change_password = 1 WHERE id = ?",
            (hash_password(temp_pw), int(user_id)),
        )
    if target.get("company_id"):
        invalidate_company_sessions(int(target["company_id"]))
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="admin_temp_password",
        target_type="user",
        target_id=str(user_id),
        company_id=target.get("company_id"),
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    return {"ok": True, "temporary_password": temp_pw, "must_change_password": True}


@router.post("/impersonate/{company_id:int}")
def admin_impersonate_company(company_id: int, request: Request, admin: dict[str, Any] = Depends(require_super_admin)):
    target = db.get_company(company_id)
    if not target:
        raise HTTPException(status_code=404, detail="Company not found.")
    # Working on a client's behalf opens their confidential data: the client must have granted access.
    if not int(target.get("is_admin") or 0) and not bool(int(target.get("is_internal") or 0)) \
            and not bool(db.profile_extra_raw(target).get("test_client")):
        from services import governance as _gov

        if not _gov.data_access_state(int(company_id)).get("granted"):
            raise HTTPException(status_code=403, detail="Ask the client for access first (Control Center › Clients › "
                                                        "Request access). You can work as the client once they approve.")
    request.session["impersonator_id"] = int(admin["id"])
    request.session["impersonator_email"] = str(admin.get("email") or "")
    request.session["company_id"] = int(company_id)
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="impersonate_start",
        target_type="company",
        target_id=str(company_id),
        company_id=int(company_id),
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    return {"ok": True, "company_id": int(company_id), "company_name": target.get("company_name")}


class TestClientPayload(BaseModel):
    company_name: str
    what_they_do: str = ""
    audience: str = ""
    offer: str = ""
    proof: str = ""
    website: str = ""
    brand_colors: str = "#0B2436"
    business_lines: list[dict] = []


@router.post("/test-clients")
def admin_create_test_client(payload: TestClientPayload, request: Request,
                             admin: dict[str, Any] = Depends(require_super_admin)):
    """A test client for trying every client screen (approved, Demo licence). Its password is random and never
    shown: staff open it with "work as this client" (impersonation), and an admin can set a real password later
    with Set password if someone needs to sign in to it directly."""
    import re as _re
    import secrets

    slug = _re.sub(r"[^a-z0-9]+", "", payload.company_name.lower())[:20] or "client"
    email = f"test+{slug}{secrets.token_hex(2)}@taslim.test"
    pw_hash = bcrypt.hashpw(secrets.token_urlsafe(32).encode()[:72], bcrypt.gensalt()).decode()
    created = db.create_company(
        email=email, password_hash=pw_hash, company_name=payload.company_name.strip()[:120],
        what_they_do=payload.what_they_do, audience=payload.audience, offer=payload.offer, proof=payload.proof,
        voice="Professional", brand_colors=payload.brand_colors or "#0B2436", website=payload.website,
        account_type="company", otp_verified=True, approval_status="approved",
        created_by_admin_id=int(admin["id"]),
    )
    cid = int(created["id"])
    extra = {"test_client": True}
    if payload.business_lines:
        from main import _clean_business_lines

        extra["business_lines"] = _clean_business_lines(payload.business_lines)
    db.set_profile_extra(cid, extra)
    licence = None
    try:
        from services import governance as _gov

        pkgs = db.list_packages()
        if pkgs:
            licence = _gov.set_license(company_id=cid, package_id=int(pkgs[-1]["id"]), billing_period="demo",
                                       starts_at=None, expires_at=None, admin_id=int(admin["id"]),
                                       note="Test client")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Test client %s has no licence: %s", cid, exc)
    db.record_audit_log(actor_id=int(admin["id"]), actor_email=str(admin.get("email") or ""),
                        action="create_test_client", target_type="company", target_id=str(cid), company_id=cid,
                        ip_address=_client_ip(request))
    return {"ok": True, "company_id": cid, "email": email, "licence": bool(licence)}


@router.post("/impersonate/stop")
def admin_stop_impersonation(request: Request):
    imp_id = request.session.pop("impersonator_id", None)
    imp_email = request.session.pop("impersonator_email", "")
    if not imp_id:
        return {"ok": True, "impersonating": False}
    prev_cid = request.session.get("company_id")
    request.session["company_id"] = int(imp_id)
    db.record_audit_log(
        actor_id=int(imp_id),
        actor_email=str(imp_email),
        action="impersonate_stop",
        target_type="company",
        target_id=str(prev_cid or ""),
        company_id=int(prev_cid) if prev_cid else None,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    return {"ok": True, "impersonating": False, "company_id": int(imp_id)}


@router.get("/audit-logs/export")
def admin_export_audit_logs_csv(company_id: int | None = None, admin: dict[str, Any] = Depends(require_admin)):
    import csv
    import io
    from fastapi.responses import Response

    if int(admin.get("is_super_admin") or 0) != 1:
        company_id = int(admin["id"])
    rows = db.list_audit_logs(company_id=company_id, limit=1000)
    buf = io.StringIO()
    writer = csv.writer(buf)
    writer.writerow(["id", "created_at", "actor_id", "actor_email", "action", "target_type", "target_id", "company_id", "ip_address"])
    for r in rows:
        writer.writerow([
            r.get("id"), r.get("created_at"), r.get("actor_id"), r.get("actor_email"),
            r.get("action"), r.get("target_type"), r.get("target_id"), r.get("company_id"), r.get("ip_address"),
        ])
    return Response(
        content=buf.getvalue(),
        media_type="text/csv",
        headers={"Content-Disposition": 'attachment; filename="audit_logs.csv"'},
    )


@router.get("/companies")
def admin_list_companies(admin: dict[str, Any] = Depends(require_super_admin)):
    rows = [c for c in db.list_all_companies() if _is_genuine_client(c)]
    result = []
    for c in rows:
        safe = {k: v for k, v in c.items() if k != "password_hash"}
        safe["subscription"] = get_subscription_summary(int(c["id"]))
        result.append(safe)
    return {"ok": True, "companies": result}


@router.post("/companies")
def admin_create_company(
    payload: AdminCreateUserPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    pw_hash = bcrypt.hashpw(payload.password.encode(), bcrypt.gensalt()).decode()
    created = db.create_company(
        email=payload.email.strip().lower(),
        password_hash=pw_hash,
        company_name=payload.company_name.strip(),
        username=payload.username.strip() or None,
        contact_number=payload.contact_number.strip(),
        account_type=payload.account_type,
        what_they_do=payload.what_they_do,
        audience=payload.audience,
        offer=payload.offer,
        proof=payload.proof,
        voice=payload.voice,
        brand_colors=payload.brand_colors,
        website=payload.website,
        is_admin=payload.is_admin,
        free_generation_enabled=payload.free_generation_enabled,
        created_by_admin_id=int(admin["id"]),
    )
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="create_company",
        target_type="company",
        target_id=str(created["id"]),
        company_id=int(created["id"]),
        ip_address=_client_ip(request),
    )
    safe = {k: v for k, v in created.items() if k != "password_hash"}
    return {"ok": True, "company": safe}


@router.post("/companies/{company_id}/suspend")
def admin_suspend_company(
    company_id: int,
    payload: AdminStatusPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    c = db.get_company(company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Company not found.")
    db.set_company_approval(
        company_id,
        approval_status="suspended",
        admin_id=int(admin["id"]),
        reason=payload.reason or "Suspended by super admin.",
    )
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="suspend_company",
        target_type="company",
        target_id=str(company_id),
        company_id=company_id,
        ip_address=_client_ip(request),
    )
    return {"ok": True, "company_id": company_id, "approval_status": "suspended"}


@router.post("/companies/{company_id}/reactivate")
def admin_reactivate_company(
    company_id: int,
    request: Request,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    c = db.get_company(company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Company not found.")
    db.set_company_approval(
        company_id,
        approval_status="approved",
        admin_id=int(admin["id"]),
        reason="",
    )
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="reactivate_company",
        target_type="company",
        target_id=str(company_id),
        company_id=company_id,
        ip_address=_client_ip(request),
    )
    return {"ok": True, "company_id": company_id, "approval_status": "approved"}


class AdminBrandKitPayload(BaseModel):
    display_name: str = ""
    primary_colour: str = "#16325C"
    secondary_colour: str = "#0F8B8D"
    website: str = ""
    email: str = ""
    phone: str = ""
    cta_text: str = ""


@router.put("/companies/{company_id}/brand")
def admin_update_company_brand(
    company_id: int,
    payload: AdminBrandKitPayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    from main import _public_brand_kit

    c = db.get_company(company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Company not found.")
    kit = db.upsert_brand_kit(
        int(company_id),
        display_name=payload.display_name,
        primary_colour=payload.primary_colour,
        secondary_colour=payload.secondary_colour,
        website=payload.website,
        email=payload.email,
        phone=payload.phone,
        cta_text=payload.cta_text,
    )
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="superadmin_update_brand_kit",
        before={},
        after={"display_name": payload.display_name, "primary_colour": payload.primary_colour},
        ip_address=_client_ip(request),
    )
    return {"ok": True, "message": "Brand kit saved.", "brand_kit": _public_brand_kit(kit)}


@router.post("/companies/{company_id}/logo")
async def admin_upload_company_logo(
    company_id: int,
    request: Request,
    logo: UploadFile = File(...),
    admin: dict[str, Any] = Depends(require_super_admin),
):
    from starlette.concurrency import run_in_threadpool
    from main import _public_brand_kit
    from services import brand_kit_service

    c = db.get_company(company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Company not found.")
    raw = await logo.read(brand_kit_service.MAX_LOGO_BYTES + 1)
    try:
        kit = await run_in_threadpool(brand_kit_service.process_and_save_logo, int(company_id), raw)
    except brand_kit_service.BrandLogoError as exc:
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    db.insert_admin_audit_log(
        actor_admin_id=int(admin["id"]),
        target_company_id=int(company_id),
        action="superadmin_upload_logo",
        before={},
        after={"logo_uploaded": True},
        ip_address=_client_ip(request),
    )
    return {"ok": True, "message": "Brand logo uploaded.", "brand_kit": _public_brand_kit(kit)}


@router.get("/companies/{company_id}/data")
def admin_read_only_company_data(
    company_id: int,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    c = db.get_company(company_id)
    if not c:
        raise HTTPException(status_code=404, detail="Company not found.")
    profile = {k: v for k, v in c.items() if k != "password_hash"}
    brand_kit = db.get_brand_kit(company_id)
    subscription = get_subscription_summary(company_id)
    content = db.list_content_history(company_id, page=1, per_page=100)
    with db.session() as conn:
        rbac_users = [
            {k: v for k, v in dict(r).items() if k != "password_hash"}
            for r in conn.execute(
                "SELECT id, company_id, name, email, role, is_active, must_change_password, created_at "
                "FROM users WHERE company_id = ? ORDER BY id DESC",
                (company_id,),
            ).fetchall()
        ]
        drafts = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM drafts WHERE company_id = ? ORDER BY id DESC LIMIT 100",
                (company_id,),
            ).fetchall()
        ]
        video_jobs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM video_jobs WHERE company_id = ? ORDER BY id DESC LIMIT 100",
                (company_id,),
            ).fetchall()
        ]
        video_pubs = [
            dict(r)
            for r in conn.execute(
                "SELECT id, job_id, company_id, platform, status, platform_post_id, platform_post_url, "
                "error_message, published_at, created_at, updated_at "
                "FROM video_publications WHERE company_id = ? ORDER BY id DESC LIMIT 100",
                (company_id,),
            ).fetchall()
        ]
        pubs = [
            dict(r)
            for r in conn.execute(
                "SELECT * FROM publications WHERE company_id = ? ORDER BY id DESC LIMIT 100",
                (company_id,),
            ).fetchall()
        ]
        # Connected accounts WITHOUT any OAuth tokens or secrets
        social_accounts = [
            {
                "platform": r["platform"],
                "account_id": r["account_id"],
                "account_name": r["account_name"],
                "status": r["status"],
                "status_message": r["status_message"],
                "updated_at": r["updated_at"],
            }
            for r in conn.execute(
                "SELECT platform, account_id, account_name, status, status_message, updated_at "
                "FROM social_connections WHERE company_id = ?",
                (company_id,),
            ).fetchall()
        ]
        li = db.get_linkedin(company_id)
        if li:
            social_accounts.append(
                {
                    "platform": "linkedin",
                    "account_id": li.get("author_urn") or li.get("person_id") or "",
                    "account_name": li.get("name") or li.get("member_name") or "",
                    "status": li.get("status") or "connected",
                    "status_message": li.get("status_message") or "",
                    "updated_at": li.get("updated_at") or "",
                }
            )
    usage = list_recent_usage(company_id=company_id, limit=100)
    return {
        "ok": True,
        "profile": profile,
        "subscription": subscription,
        "rbac_users": rbac_users,
        "brand_kit": brand_kit,
        "drafts": drafts,
        "video_jobs": video_jobs,
        "video_publications": video_pubs,
        "content_items": content.get("items") or [],
        "publications": pubs,
        "connected_accounts": social_accounts,
        "monthly_usage": usage,
    }


@router.get("/platform-content")
def admin_platform_content(admin: dict[str, Any] = Depends(require_super_admin)):
    """Platform-wide Super Admin view of all generated videos, drafts, and publications across every company."""
    with db.session() as conn:
        video_jobs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT vj.*, c.company_name, c.email AS company_email
                FROM video_jobs vj
                LEFT JOIN companies c ON c.id = vj.company_id
                ORDER BY vj.id DESC LIMIT 200
                """
            ).fetchall()
        ]
        drafts = [
            dict(r)
            for r in conn.execute(
                """
                SELECT d.id, d.company_id, c.company_name, c.email AS company_email,
                       d.image_status AS status, d.caption, d.linkedin_post_id AS linkedin_post_urn, d.created_at
                FROM drafts d
                LEFT JOIN companies c ON c.id = d.company_id
                ORDER BY d.id DESC LIMIT 200
                """
            ).fetchall()
        ]
        pubs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT p.id, p.company_id, c.company_name, c.email AS company_email,
                       p.platform, p.status, '' AS caption, p.external_post_id AS platform_post_id,
                       p.external_url AS platform_post_url,
                       p.error_message, p.published_at, p.created_at, 'publication' AS source
                FROM publications p
                LEFT JOIN companies c ON c.id = p.company_id
                ORDER BY p.id DESC LIMIT 200
                """
            ).fetchall()
        ]
        vpubs = [
            dict(r)
            for r in conn.execute(
                """
                SELECT vp.id, vp.company_id, c.company_name, c.email AS company_email,
                       vp.platform, vp.status, vp.caption, vp.platform_post_id, vp.platform_post_url,
                       vp.error_message, vp.published_at, vp.created_at, 'video_publication' AS source
                FROM video_publications vp
                LEFT JOIN companies c ON c.id = vp.company_id
                ORDER BY vp.id DESC LIMIT 200
                """
            ).fetchall()
        ]
    all_pubs = sorted(pubs + vpubs, key=lambda x: str(x.get("created_at") or ""), reverse=True)[:250]
    from services.counts import published_count as _published_count

    published_count = _published_count()  # one definition for every screen (F-24)
    failed_count = sum(1 for p in all_pubs if str(p.get("status") or "").upper() == "FAILED")
    return {
        "ok": True,
        "summary": {
            "total_video_jobs": len(video_jobs),
            "total_drafts": len(drafts),
            "total_publications": len(all_pubs),
            "published_count": published_count,
            "failed_count": failed_count,
        },
        "video_jobs": video_jobs,
        "drafts": drafts,
        "publications": all_pubs,
    }


class RbacUserCreatePayload(BaseModel):
    email: str
    name: str = ""
    password: str = ""
    role: str = "member"
    company_id: int | None = None
    must_change_password: bool = True


class RbacUserUpdatePayload(BaseModel):
    name: str | None = None
    role: str | None = None
    is_active: bool | None = None
    company_id: int | None = None
    must_change_password: bool | None = None


@router.post("/rbac/users")
def admin_create_rbac_user(
    payload: RbacUserCreatePayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_team_admin),
):
    import secrets
    from services.rbac import ROLES, hash_password

    email_norm = payload.email.strip().lower()
    if not email_norm or "@" not in email_norm:
        raise HTTPException(status_code=400, detail="Valid email is required.")
    if db.get_user_by_email(email_norm):
        raise HTTPException(status_code=409, detail="User with this email already exists.")
    role = payload.role.strip().lower()
    if role not in ROLES:
        raise HTTPException(status_code=400, detail=f"Role must be one of {ROLES}.")
    if int(admin.get("is_super_admin") or 0) != 1:
        if role == "super_admin":
            raise HTTPException(status_code=403, detail="Only Super Admin can assign super_admin role.")
        company_id = int(admin["id"])
    else:
        company_id = payload.company_id

    raw_pw = payload.password.strip() or (secrets.token_urlsafe(10) + "!A1")
    created = db.create_user(
        company_id=company_id,
        name=payload.name.strip() or email_norm.split("@")[0],
        email=email_norm,
        password_hash=hash_password(raw_pw),
        role=role,
        must_change_password=payload.must_change_password,
    )
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="create_rbac_user",
        target_type="user",
        target_id=str(created.get("id") or ""),
        company_id=company_id,
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    safe = {k: v for k, v in created.items() if k != "password_hash"}
    return {"ok": True, "user": safe}


@router.patch("/rbac/users/{user_id}")
def admin_update_rbac_user(
    user_id: int,
    payload: RbacUserUpdatePayload,
    request: Request,
    admin: dict[str, Any] = Depends(require_team_admin),
):
    from services.rbac import ROLES

    target = db.get_user_by_id(user_id)
    if not target:
        raise HTTPException(status_code=404, detail="User not found.")
    if int(admin.get("is_super_admin") or 0) != 1 and target.get("company_id") != admin.get("id"):
        raise HTTPException(status_code=403, detail="Cannot modify users outside your company.")
    if payload.role is not None and payload.role.strip().lower() not in ROLES:
        raise HTTPException(status_code=400, detail=f"Role must be one of {ROLES}.")
    if payload.role == "super_admin" and int(admin.get("is_super_admin") or 0) != 1:
        raise HTTPException(status_code=403, detail="Only Super Admin can assign super_admin role.")

    updated = db.update_user_fields(
        user_id,
        name=payload.name,
        role=payload.role,
        is_active=payload.is_active,
        company_id=payload.company_id,
        must_change_password=payload.must_change_password,
    )
    db.record_audit_log(
        actor_id=int(admin["id"]),
        actor_email=str(admin.get("email") or ""),
        action="update_rbac_user",
        target_type="user",
        target_id=str(user_id),
        company_id=(updated or {}).get("company_id"),
        ip_address=_client_ip(request),
        user_agent=request.headers.get("user-agent", ""),
    )
    safe = {k: v for k, v in (updated or {}).items() if k != "password_hash"}
    return {"ok": True, "user": safe}


@router.post("/rbac/users/{user_id}/activate")
def admin_activate_rbac_user(user_id: int, request: Request, admin: dict[str, Any] = Depends(require_team_admin)):
    return admin_update_rbac_user(user_id, RbacUserUpdatePayload(is_active=True), request, admin)


@router.post("/rbac/users/{user_id}/deactivate")
def admin_deactivate_rbac_user(user_id: int, request: Request, admin: dict[str, Any] = Depends(require_team_admin)):
    return admin_update_rbac_user(user_id, RbacUserUpdatePayload(is_active=False), request, admin)


@router.get("/users/{user_id}/content")
def admin_user_content_history(
    user_id: int,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    u = db.get_user_by_id(user_id)
    if not u:
        raise HTTPException(status_code=404, detail="User not found.")
    cid = u.get("company_id")
    content = db.list_content_history(cid, page=1, per_page=100, days=None)
    with db.session() as conn:
        drafts = [dict(r) for r in conn.execute("SELECT * FROM drafts WHERE company_id = ? ORDER BY id DESC", (int(cid or 0),)).fetchall()] if cid else []
        video_jobs = [dict(r) for r in conn.execute("SELECT * FROM video_jobs WHERE company_id = ? ORDER BY id DESC", (int(cid or 0),)).fetchall()] if cid else []
        pubs = [dict(r) for r in conn.execute("SELECT * FROM publications WHERE company_id = ? ORDER BY id DESC", (int(cid or 0),)).fetchall()] if cid else []
    safe_user = {k: v for k, v in u.items() if k != "password_hash"}
    return {
        "ok": True,
        "user": safe_user,
        "content_items": content.get("items") or [],
        "drafts": drafts,
        "video_jobs": video_jobs,
        "publications": pubs,
    }


@router.get("/content-history")
def admin_unrestricted_content_history(
    company_id: int | None = None,
    page: int = 1,
    per_page: int = 25,
    platform: str | None = None,
    status: str | None = None,
    date_from: str | None = None,
    date_to: str | None = None,
    q: str | None = None,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    res = db.list_content_history(
        company_id,
        page=page,
        per_page=per_page,
        date_from=date_from,
        date_to=date_to,
        days=None,
        platform=platform,
        status=status,
        q=q,
        include_deleted=True,
    )
    return {"ok": True, **res}


def _analytics_date_bounds(date_range: str, date_from: str | None, date_to: str | None) -> tuple[str | None, str | None]:
    import os
    from datetime import datetime, timedelta, timezone
    from zoneinfo import ZoneInfo

    tz_name = (os.getenv("APP_TIMEZONE") or "UTC").strip() or "UTC"
    try:
        tz = ZoneInfo(tz_name)
    except Exception:
        tz = timezone.utc
    now_local = datetime.now(tz)
    dr = (date_range or "30d").strip().lower()
    if dr == "all":
        return None, None
    if dr == "custom":
        df = f"{date_from.strip()}T00:00:00" if date_from and len(date_from.strip()) == 10 else (date_from or None)
        dt = f"{date_to.strip()}T23:59:59" if date_to and len(date_to.strip()) == 10 else (date_to or None)
        return df, dt
    days_map = {"7d": 7, "30d": 30, "90d": 90}
    days = days_map.get(dr, 30)
    start_utc = (now_local - timedelta(days=days)).astimezone(timezone.utc).isoformat(timespec="seconds")
    return start_utc, None


def _norm_pub_status(raw: str | None) -> str:
    s = str(raw or "").strip().lower()
    if s in ("published", "published_manually"):
        return "published"
    if s in ("failed", "error"):
        return "failed"
    if s in ("scheduled", "queued"):
        return "scheduled"
    if s in ("draft", "ready", "pending"):
        return "draft"
    return "generated"


def _query_analytics_dataset(
    *,
    company_id: int | None = None,
    date_range: str = "30d",
    date_from: str | None = None,
    date_to: str | None = None,
    platform: str = "all",
    content_type: str = "all",
    status: str = "all",
) -> dict[str, Any]:
    df, dt = _analytics_date_bounds(date_range, date_from, date_to)
    plat_filter = (platform or "all").strip().lower()
    type_filter = (content_type or "all").strip().lower()
    status_filter = (status or "all").strip().lower()

    def _date_clause(col: str, params: list[Any]) -> str:
        clauses: list[str] = []
        if df:
            clauses.append(f"{col} >= ?")
            params.append(df)
        if dt:
            clauses.append(f"{col} <= ?")
            params.append(dt)
        return (" AND " + " AND ".join(clauses)) if clauses else ""

    with db.session() as conn:
        all_companies = [
            dict(r)
            for r in conn.execute("SELECT * FROM companies ORDER BY id ASC").fetchall()
        ]
        companies = [c for c in all_companies if _is_genuine_client(c)]
        genuine_ids = {int(c["id"]) for c in companies}
        # Aggregate social connections per company (no tokens)
        conn_plats: dict[int, set[str]] = {}
        for r in conn.execute("SELECT company_id, platform FROM social_connections WHERE status = 'connected'").fetchall():
            conn_plats.setdefault(int(r["company_id"]), set()).add(str(r["platform"]))
        for r in conn.execute("SELECT company_id FROM linkedin_connections").fetchall():
            conn_plats.setdefault(int(r["company_id"]), set()).add("linkedin")

        # 1) Unique generated content: video_jobs + drafts + standalone content_items
        vj_params: list[Any] = []
        vj_sql = "SELECT * FROM video_jobs WHERE 1=1"
        if company_id is not None:
            vj_sql += " AND company_id = ?"
            vj_params.append(int(company_id))
        vj_sql += _date_clause("created_at", vj_params)
        vj_rows = [dict(r) for r in conn.execute(vj_sql, vj_params).fetchall()]

        dr_params: list[Any] = []
        dr_sql = "SELECT * FROM drafts WHERE 1=1"
        if company_id is not None:
            dr_sql += " AND company_id = ?"
            dr_params.append(int(company_id))
        dr_sql += _date_clause("created_at", dr_params)
        dr_rows = [dict(r) for r in conn.execute(dr_sql, dr_params).fetchall()]

        ci_params: list[Any] = []
        ci_sql = "SELECT * FROM content_items WHERE 1=1"
        if company_id is not None:
            ci_sql += " AND company_id = ?"
            ci_params.append(int(company_id))
        ci_sql += _date_clause("created_at", ci_params)
        ci_rows = [dict(r) for r in conn.execute(ci_sql, ci_params).fetchall()]

        # 2) Publishing attempts (publications + video_publications)
        pub_params: list[Any] = []
        pub_sql = (
            "SELECT id, company_id, content_item_id, platform, status, external_post_id, external_url, "
            "error_message, published_at, created_at FROM publications WHERE 1=1"
        )
        if company_id is not None:
            pub_sql += " AND company_id = ?"
            pub_params.append(int(company_id))
        pub_sql += _date_clause("created_at", pub_params)
        pub_rows = [dict(r) for r in conn.execute(pub_sql, pub_params).fetchall()]

        vp_params: list[Any] = []
        vp_sql = (
            "SELECT id, job_id, company_id, platform, status, platform_post_id, platform_post_url, "
            "error_message, published_at, created_at FROM video_publications WHERE 1=1"
        )
        if company_id is not None:
            vp_sql += " AND company_id = ?"
            vp_params.append(int(company_id))
        vp_sql += _date_clause("created_at", vp_params)
        vp_rows = [dict(r) for r in conn.execute(vp_sql, vp_params).fetchall()]

    import json as _json

    # Build unified, deduplicated generated items + publication records
    gen_items: list[dict[str, Any]] = []
    seen_vj: set[int] = set()
    seen_dr: set[int] = set()

    for v in vj_rows:
        seen_vj.add(int(v["id"]))
        tp = "facebook_page"
        try:
            tp = str((_json.loads(v.get("settings_json") or "{}")).get("target_platform") or "facebook_page")
        except Exception:
            pass
        st = "generated" if str(v.get("status") or "").upper() in ("COMPLETED", "SUCCEEDED") else (
            "failed" if str(v.get("status") or "").upper() == "FAILED" else "draft"
        )
        gen_items.append({
            "uid": f"vj-{v['id']}",
            "company_id": int(v["company_id"]),
            "kind": "video",
            "platform": tp,
            "status": st,
            "title": str(v.get("prompt") or "")[:140],
            "created_at": str(v.get("created_at") or ""),
            "published_at": None,
            "post_url": "",
            "error_message": "",
            "deleted_at": v.get("deleted_at"),
            "deleted_by_user": bool(v.get("deleted_at")),
        })

    for d in dr_rows:
        seen_dr.add(int(d["id"]))
        st = "published" if d.get("linkedin_post_id") else "draft"
        gen_items.append({
            "uid": f"dr-{d['id']}",
            "company_id": int(d["company_id"]),
            "kind": "image",
            "platform": "linkedin",
            "status": st,
            "title": str(d.get("caption") or "")[:140],
            "created_at": str(d.get("created_at") or ""),
            "published_at": str(d.get("created_at") or "") if st == "published" else None,
            "post_url": "",
            "error_message": "",
            "deleted_at": d.get("deleted_at"),
            "deleted_by_user": bool(d.get("deleted_at")),
        })

    ci_kind_by_id: dict[int, str] = {}
    for ci in ci_rows:
        ci_kind_by_id[int(ci["id"])] = str(ci.get("kind") or "video")
        try:
            meta = _json.loads(ci.get("settings_json") or "{}")
        except Exception:
            meta = {}
        if meta.get("video_job_id") in seen_vj or meta.get("draft_id") in seen_dr:
            continue
        gen_items.append({
            "uid": f"ci-{ci['id']}",
            "company_id": int(ci["company_id"]),
            "kind": str(ci.get("kind") or "video"),
            "platform": str(meta.get("target_platform") or "linkedin"),
            "status": _norm_pub_status(ci.get("status")),
            "title": str(ci.get("title") or ci.get("caption") or "")[:140],
            "created_at": str(ci.get("created_at") or ""),
            "published_at": None,
            "post_url": "",
            "error_message": "",
            "deleted_at": ci.get("deleted_at"),
            "deleted_by_user": bool(ci.get("deleted_at")),
        })

    pub_attempts: list[dict[str, Any]] = []
    for p in pub_rows:
        pub_attempts.append({
            "uid": f"pub-{p['id']}",
            "company_id": int(p["company_id"]),
            "kind": ci_kind_by_id.get(int(p.get("content_item_id") or 0), "image"),
            "platform": str(p.get("platform") or ""),
            "status": _norm_pub_status(p.get("status")),
            "title": "",
            "created_at": str(p.get("created_at") or ""),
            "published_at": p.get("published_at"),
            "post_url": str(p.get("external_url") or ""),
            "error_message": str(p.get("error_message") or ""),
        })
    for vp in vp_rows:
        pub_attempts.append({
            "uid": f"vp-{vp['id']}",
            "company_id": int(vp["company_id"]),
            "kind": "video",
            "platform": str(vp.get("platform") or ""),
            "status": _norm_pub_status(vp.get("status")),
            "title": f"Video #{vp['job_id']}",
            "created_at": str(vp.get("created_at") or ""),
            "published_at": vp.get("published_at"),
            "post_url": str(vp.get("platform_post_url") or ""),
            "error_message": str(vp.get("error_message") or ""),
        })

    def _matches(item: dict[str, Any], *, apply_status: bool = True) -> bool:
        if plat_filter != "all" and str(item["platform"]).lower() != plat_filter:
            return False
        if type_filter != "all":
            if type_filter == "draft" and item["status"] != "draft":
                return False
            elif type_filter in ("video", "image") and item["kind"] != type_filter:
                return False
        if apply_status and status_filter != "all" and item["status"] != status_filter:
            return False
        return True

    filtered_gen = [x for x in gen_items if x["company_id"] in genuine_ids and _matches(x)]
    filtered_pubs = [x for x in pub_attempts if x["company_id"] in genuine_ids and _matches(x)]

    total_generated = len(filtered_gen)
    total_videos = sum(1 for x in filtered_gen if x["kind"] == "video")
    total_posts = sum(1 for x in filtered_gen if x["kind"] != "video")
    total_drafts = sum(1 for x in filtered_gen if x["status"] == "draft")
    total_published = sum(1 for x in filtered_pubs if x["status"] == "published")
    total_failed = sum(1 for x in filtered_pubs if x["status"] == "failed")

    # Timeline & platform breakdown
    timeline_map: dict[str, dict[str, Any]] = {}
    plat_map: dict[str, dict[str, Any]] = {}
    for x in filtered_gen:
        day = x["created_at"][:10] or "unknown"
        t = timeline_map.setdefault(day, {"date": day, "generated": 0, "published": 0, "failed": 0})
        t["generated"] += 1
        pm = plat_map.setdefault(x["platform"], {"platform": x["platform"], "generated": 0, "published": 0, "failed": 0})
        pm["generated"] += 1
    for x in filtered_pubs:
        day = str(x.get("published_at") or x["created_at"])[:10] or "unknown"
        t = timeline_map.setdefault(day, {"date": day, "generated": 0, "published": 0, "failed": 0})
        pm = plat_map.setdefault(x["platform"], {"platform": x["platform"], "generated": 0, "published": 0, "failed": 0})
        if x["status"] == "published":
            t["published"] += 1
            pm["published"] += 1
        elif x["status"] == "failed":
            t["failed"] += 1
            pm["failed"] += 1

    timeline = sorted((v for k, v in timeline_map.items() if k != "unknown"), key=lambda r: r["date"])
    platform_breakdown = sorted(plat_map.values(), key=lambda r: (r["generated"] + r["published"]), reverse=True)

    # Per-client aggregation
    by_co: dict[int, dict[str, Any]] = {}
    for c in companies:
        cid = int(c["id"])
        by_co[cid] = {
            "id": cid,
            "company_name": c["company_name"],
            "email": c["email"],
            "approval_status": c.get("approval_status") or "approved",
            "account_type": c.get("account_type") or "company",
            "generated": 0,
            "videos": 0,
            "posts": 0,
            "published": 0,
            "drafts": 0,
            "failed": 0,
            "platforms": sorted(conn_plats.get(cid, set())),
            "last_activity": "",
        }
    for x in filtered_gen:
        row = by_co.get(x["company_id"])
        if row:
            row["generated"] += 1
            if x["kind"] == "video":
                row["videos"] += 1
            else:
                row["posts"] += 1
            if x["status"] == "draft":
                row["drafts"] += 1
            if x["created_at"] > row["last_activity"]:
                row["last_activity"] = x["created_at"]
    for x in filtered_pubs:
        row = by_co.get(x["company_id"])
        if row:
            if x["status"] == "published":
                row["published"] += 1
            elif x["status"] == "failed":
                row["failed"] += 1
            ts = str(x.get("published_at") or x["created_at"])
            if ts > row["last_activity"]:
                row["last_activity"] = ts

    combined_items = sorted(filtered_pubs + filtered_gen, key=lambda r: r["created_at"], reverse=True)
    return {
        "companies": companies,
        "overview": {
            "total_clients": len(companies),
            "active_clients": sum(1 for c in companies if str(c.get("approval_status") or "").lower() == "approved"),
            "total_generated": total_generated,
            "total_videos": total_videos,
            "total_posts": total_posts,
            "total_published": total_published,
            "total_failed": total_failed,
            "total_drafts": total_drafts,
        },
        "timeline": timeline,
        "platform_breakdown": platform_breakdown,
        "client_rows": list(by_co.values()),
        "items": combined_items,
    }


@router.get("/analytics")
def admin_analytics(
    company_id: int | None = None,
    date_range: str = "30d",
    date_from: str | None = None,
    date_to: str | None = None,
    platform: str = "all",
    content_type: str = "all",
    status: str = "all",
    search: str = "",
    sort_by: str = "generated",
    sort_dir: str = "desc",
    page: int = 1,
    per_page: int = 10,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    data = _query_analytics_dataset(
        company_id=company_id,
        date_range=date_range,
        date_from=date_from,
        date_to=date_to,
        platform=platform,
        content_type=content_type,
        status=status,
    )
    rows = data["client_rows"]
    if company_id is not None:
        rows = [r for r in rows if r["id"] == int(company_id)]
    if search.strip():
        q = search.strip().lower()
        rows = [r for r in rows if q in r["company_name"].lower() or q in r["email"].lower()]
    sort_key = sort_by if sort_by in ("company_name", "generated", "published", "drafts", "failed", "last_activity") else "generated"
    if sort_key in ("generated", "published", "drafts", "failed"):
        rows.sort(key=lambda r: int(r.get(sort_key) or 0), reverse=(sort_dir.lower() != "asc"))
    else:
        rows.sort(key=lambda r: str(r.get(sort_key) or "").lower(), reverse=(sort_dir.lower() != "asc"))

    page = max(1, int(page))
    per_page = max(1, min(50, int(per_page)))
    total_clients = len(rows)
    total_pages = max(1, (total_clients + per_page - 1) // per_page)
    paged_clients = rows[(page - 1) * per_page : page * per_page]

    return {
        "ok": True,
        "overview": data["overview"],
        "timeline": data["timeline"],
        "platform_breakdown": data["platform_breakdown"],
        "clients": paged_clients,
        "client_options": [{"id": c["id"], "company_name": c["company_name"], "email": c["email"]} for c in data["companies"]],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total_clients,
            "total_pages": total_pages,
        },
    }


@router.get("/clients/{company_id}/analytics")
def admin_client_analytics(
    company_id: int,
    date_range: str = "30d",
    date_from: str | None = None,
    date_to: str | None = None,
    platform: str = "all",
    content_type: str = "all",
    status: str = "all",
    page: int = 1,
    per_page: int = 15,
    admin: dict[str, Any] = Depends(require_super_admin),
):
    c = db.get_company(company_id)
    if not c or not _is_genuine_client(c):
        raise HTTPException(status_code=404, detail="Client not found.")
    data = _query_analytics_dataset(
        company_id=company_id,
        date_range=date_range,
        date_from=date_from,
        date_to=date_to,
        platform=platform,
        content_type=content_type,
        status=status,
    )
    items = data["items"]
    page = max(1, int(page))
    per_page = max(1, min(50, int(per_page)))
    total = len(items)
    total_pages = max(1, (total + per_page - 1) // per_page)
    ov = data["overview"]
    attempts = ov["total_published"] + ov["total_failed"]
    success_rate = round((ov["total_published"] / attempts) * 100, 1) if attempts > 0 else 0.0
    return {
        "ok": True,
        "client": {k: v for k, v in c.items() if k != "password_hash"},
        "subscription": get_subscription_summary(company_id),
        "summary": {**ov, "success_rate": success_rate},
        "timeline": data["timeline"],
        "platform_breakdown": data["platform_breakdown"],
        "items": items[(page - 1) * per_page : page * per_page],
        "pagination": {
            "page": page,
            "per_page": per_page,
            "total": total,
            "total_pages": total_pages,
        },
    }




_PAID_PROVIDERS = ("fal", "openai_video")
_MODEL_NAMES = {
    "fal-ai/kling-video/v2.5-turbo/pro/text-to-video": "Kling 2.5 (realistic / 3D animated scenes)",
    "fal-ai/veo3.1/fast": "Veo 3.1 (speaking scenes)",
    "fal-ai/bytedance/omnihuman/v2": "OmniHuman 2.0 (talking presenter)",
    "fal-ai/kling-video/ai-avatar/v2/standard": "Kling Avatar Std (talking presenter)",
    "fal-ai/kling-video/ai-avatar/v2/pro": "Kling Avatar Pro (talking presenter)",
    "minimax/h3-max/lip-sync/image-to-video": "H3 lip sync (talking presenter)",
    "openai/ai-scene-video-v1": "OpenAI scenes",
}


@router.get("/ai-spend")
def admin_ai_spend(days: int = 30, admin: dict[str, Any] = Depends(require_super_admin)):
    """Paid AI video spend (fal.ai / OpenAI) per client and per model, plus free video count, for the last
    `days` days. Uses the actual cost when the provider reported it, else the approved estimate."""
    from datetime import datetime, timedelta, timezone

    days = max(1, min(int(days or 30), 366))
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime("%Y-%m-%dT%H:%M:%S")
    names: dict[int, str] = {}
    rows: list[Any] = []
    with db.session() as conn:
        for r in conn.execute("SELECT id, company_name FROM companies").fetchall():
            names[int(r[0])] = str(r[1] or f"Client #{r[0]}")
        rows = conn.execute(
            "SELECT company_id, provider, model, status, estimated_cost_usd, actual_cost_usd "
            "FROM video_jobs WHERE created_at >= ?",
            (since,),
        ).fetchall()
    by_client: dict[int, dict[str, Any]] = {}
    by_model: dict[str, dict[str, Any]] = {}
    total = 0.0
    paid_count = free_count = 0
    for company_id, provider, model, status, est, act in rows:
        if str(provider or "") not in _PAID_PROVIDERS:
            free_count += 1
            continue
        # Failed/cancelled jobs that never reported a cost spent nothing billable.
        cost = float(act) if act not in (None, "") else (
            0.0 if str(status or "").upper() in ("FAILED", "CANCELLED", "REJECTED") else float(est or 0)
        )
        paid_count += 1
        total += cost
        cid = int(company_id or 0)
        c = by_client.setdefault(cid, {"company_id": cid, "company_name": names.get(cid, f"Client #{cid}"),
                                       "videos": 0, "usd": 0.0})
        c["videos"] += 1
        c["usd"] += cost
        m = by_model.setdefault(str(model), {"model": str(model), "label": _MODEL_NAMES.get(str(model), str(model)),
                                             "videos": 0, "usd": 0.0})
        m["videos"] += 1
        m["usd"] += cost
    rnd = lambda items: sorted(({**i, "usd": round(i["usd"], 2)} for i in items), key=lambda i: -i["usd"])  # noqa: E731
    return {
        "ok": True,
        "days": days,
        "total_usd": round(total, 2),
        "paid_videos": paid_count,
        "free_videos": free_count,
        "by_client": rnd(by_client.values()),
        "by_model": rnd(by_model.values()),
        "note": "Your real fal.ai balance is on the fal.ai dashboard (Billing). These figures are what Taslim ordered.",
    }
