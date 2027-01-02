from __future__ import annotations

from typing import Any

import asyncio
import json
import logging
import os
import re
import secrets
from contextlib import asynccontextmanager
from pathlib import Path

import bcrypt
from dotenv import load_dotenv
from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse, RedirectResponse, Response
from pydantic import BaseModel
from starlette.concurrency import run_in_threadpool
from starlette.middleware.sessions import SessionMiddleware

import db
import generate
from video.social.post_format import format_post
import linkedin
import temp_storage
import theme
from guidelines.brand_guidelines import resolve_brand_guidelines
from guidelines.visual_styles import LINKEDIN_FORMATS, VISUAL_STYLES
from video.router import page_router as video_page_router, router as video_router
from video.social import apps as social_apps, oauth as social_oauth, service as social_service
from video.storage import video_cleanup_loop

load_dotenv()

ROOT = Path(__file__).resolve().parent
FRONTEND = ROOT / "frontend"
FRONTEND_DIST = FRONTEND / "dist"
logger = logging.getLogger("postroom")
_cleanup_task: asyncio.Task[None] | None = None
_video_cleanup_task: asyncio.Task[None] | None = None


@asynccontextmanager
async def lifespan(_app: FastAPI):
    global _cleanup_task, _video_cleanup_task
    if _env_bool("AUTO_MIGRATE", True):
        # SQL Server: apply pending additive Alembic revisions (e.g. licensing / approvals / 2FA tables).
        try:
            from alembic import command as _alembic_command
            from alembic.config import Config as _AlembicConfig

            _cfg = _AlembicConfig(str(Path(__file__).resolve().parent / "alembic.ini"))
            _cfg.set_main_option("script_location", str(Path(__file__).resolve().parent / "alembic"))
            await run_in_threadpool(_alembic_command.upgrade, _cfg, "head")
            # alembic.ini's logging config sets the root logger to WARN, which hid every Postroom INFO line
            # (footage checks, image post links, timings). LOG_LEVEL (default INFO) brings them back.
            logging.getLogger("postroom").setLevel(os.getenv("LOG_LEVEL", "INFO").upper())
            logger.info("Database migrations are up to date (alembic head).")
        except Exception as exc:  # noqa: BLE001 - the app still starts; run `alembic upgrade head` by hand
            logger.warning("Automatic database migration failed (run 'alembic upgrade head'): %s", exc)
    db.init_db()

    def _warm_up() -> None:
        """Open the database pool and load the heavy modules once at start-up, so the first visitor does not
        wait several seconds for them (the reviewer saw one 8.7 s first request, then 0.15 s)."""
        try:
            import generate  # noqa: F401
            import video.router  # noqa: F401
            from services.entitlements import get_subscription_summary  # noqa: F401

            with db.session() as conn:
                conn.execute("SELECT 1").fetchone()
        except Exception as exc:  # noqa: BLE001
            logger.info("Warm-up skipped: %s", exc)

    asyncio.get_running_loop().run_in_executor(None, _warm_up)
    try:
        from services.rbac import bootstrap_superadmin

        bootstrap_superadmin()
    except Exception as exc:  # noqa: BLE001
        logger.warning("Super admin bootstrap failed: %s", exc)
    try:
        stuck = db.recover_stuck_publishing()
        if stuck:
            logger.warning("%d LinkedIn publish(es) were interrupted by a restart; flagged for user check.", stuck)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Publish recovery check failed: %s", exc)
    stop_event = asyncio.Event()
    _cleanup_task = asyncio.create_task(temp_storage.cleanup_loop(stop_event))
    _video_cleanup_task = asyncio.create_task(video_cleanup_loop(stop_event))
    # License expiry reminders (client + admin, in-app and email): checked every few hours.
    from services.license_reminders import reminder_loop

    _reminder_task = asyncio.create_task(reminder_loop(stop_event))  # noqa: F841 - stops with stop_event
    # Say plainly which database, media folder and video engine this process uses (dev and live must differ).
    try:
        import re as _re

        from temp_storage import get_storage
        from video.providers import higgsfield_provider as _hf
        from video.storage import get_video_storage

        _url = os.getenv("POSTROOM_DB_URL") or os.getenv("DATABASE_URL") or ""
        _dbname = (_re.search(r"DATABASE%3D([^%;&]+)|DATABASE=([^;&]+)|/([^/?]+)\?", _url) or [None, None, None, None])
        _dbname = next((g for g in (_dbname.groups() if hasattr(_dbname, "groups") else []) if g), "?")
        logger.warning("This server uses database %s | images %s | videos %s | Higgsfield %s", _dbname,
                       getattr(get_storage(), "base_dir", "?"), get_video_storage().base_dir,
                       "ON" if _hf.enabled() else "OFF (no HF_KEY)")
    except Exception:  # noqa: BLE001
        logger.debug("Startup summary skipped", exc_info=True)
    # Saved channel return addresses still on ngrok/localhost move to the live address (PUBLIC_BASE_URL).
    from video.social.apps import replace_temporary_redirects

    for line in replace_temporary_redirects():
        logger.info("Return address updated: %s", line)
    try:
        _repair_email_websites()
    except Exception:  # noqa: BLE001
        logger.warning("Could not repair website fields", exc_info=True)
    # Media still on disk gets the 12-month keep time (F-14), also when an older setting gave it a day.
    try:
        _extend_media_expiry()
    except Exception:  # noqa: BLE001 - never block start-up over this
        logger.warning("Could not extend media keep time", exc_info=True)
    # Calendar: publishes scheduled posts and videos once, every minute (several processes are safe).
    from services.scheduler import scheduler_loop

    _schedule_task = asyncio.create_task(scheduler_loop(stop_event))  # noqa: F841 - stops with stop_event
    # Warnings before files are removed, and alerts for failed videos and broken connections.
    from services.monitoring import monitoring_loop

    _monitor_task = asyncio.create_task(monitoring_loop(stop_event))  # noqa: F841 - stops with stop_event
    import threading

    worker_stop = threading.Event()
    worker_thread: threading.Thread | None = None
    if _env_bool("VIDEO_WORKER_EMBEDDED", False):
        from video.worker import start_embedded_worker

        worker_thread = start_embedded_worker(worker_stop)
        logger.info("Embedded video worker started (VIDEO_WORKER_EMBEDDED=true).")
    try:
        yield
    finally:
        worker_stop.set()
        stop_event.set()
        for task in (_cleanup_task, _video_cleanup_task):
            if task is not None:
                task.cancel()
                try:
                    await task
                except asyncio.CancelledError:
                    pass
        _cleanup_task = None
        _video_cleanup_task = None
        if worker_thread is not None:
            # Let the worker release its DB connection before reload/exit; it is a daemon thread,
            # so a long in-flight job cannot block shutdown beyond this bound (its claim is recovered later).
            await asyncio.to_thread(worker_thread.join, 5.0)


def _env_bool(name: str, default: bool = False) -> bool:
    raw = os.getenv(name, "").strip().lower()
    if not raw:
        return default
    return raw in ("1", "true", "yes", "on")


def _allowed_origins() -> list[str]:
    raw = os.getenv("ALLOWED_ORIGINS", "").strip()
    if not raw:
        return []
    return [origin.strip().rstrip("/") for origin in raw.split(",") if origin.strip()]


if not os.getenv("SESSION_SECRET", "").strip():
    logger.warning(
        "SESSION_SECRET is not set: using a random per-process key. Every restart (and every extra "
        "uvicorn worker) will log users out. Set SESSION_SECRET in .env before any demo or deployment."
    )

def _is_production() -> bool:
    return _env_bool("APP_PRODUCTION", os.getenv("APP_ENV", "").strip().lower() == "production")


from routers.admin_router import router as admin_router

app = FastAPI(title="Taslim", lifespan=lifespan)
app.include_router(video_page_router)
app.include_router(video_router)
app.include_router(admin_router)
from routers.governance_router import router as governance_router  # noqa: E402

app.include_router(governance_router)
from routers.credits_router import router as credits_router  # noqa: E402

app.include_router(credits_router)


class _SuspendedAccountGuard:
    """Runs inside SessionMiddleware on every /api/ request: a suspended or rejected client (and its team members)
    loses access immediately, including sessions opened before the suspension. Admins working as the client keep
    access. Status is cached for 15 s per company."""

    _cache: dict[int, tuple[float, bool]] = {}
    _OPEN = ("/api/auth/", "/api/health", "/api/public/")

    def __init__(self, app_: Any) -> None:
        self.app = app_

    @classmethod
    def _blocked(cls, company_id: int) -> bool:
        import time as _t

        hit = cls._cache.get(company_id)
        if hit and _t.monotonic() - hit[0] < 15:
            return hit[1]
        c = db.get_company(company_id) or {}
        blocked = str(c.get("approval_status") or "") in ("suspended", "rejected") and not int(c.get("is_admin") or 0)
        cls._cache[company_id] = (_t.monotonic(), blocked)
        return blocked

    async def __call__(self, scope: Any, receive: Any, send: Any) -> None:
        path = scope.get("path") or ""
        if scope.get("type") == "http" and path.startswith("/api/") and not path.startswith(self._OPEN):
            sess = scope.get("session") or {}
            cid = sess.get("company_id")
            if cid is None and sess.get("user_id"):
                try:
                    u = db.get_user_by_id(int(sess["user_id"])) or {}
                    cid = u.get("company_id")
                except Exception:  # noqa: BLE001
                    cid = None
            if cid and not sess.get("impersonator_id"):
                from starlette.concurrency import run_in_threadpool

                try:
                    blocked = await run_in_threadpool(self._blocked, int(cid))
                except Exception:  # noqa: BLE001 - never lock everyone out on a lookup error
                    blocked = False
                if blocked:
                    sess.clear()
                    resp = JSONResponse({"ok": False, "code": "ACCOUNT_SUSPENDED",
                                         "message": "This account is suspended. Contact your administrator."},
                                        status_code=403)
                    await resp(scope, receive, send)
                    return
        await self.app(scope, receive, send)


app.add_middleware(_SuspendedAccountGuard)  # added before SessionMiddleware, so it runs inside it
app.add_middleware(
    SessionMiddleware,
    secret_key=os.getenv("SESSION_SECRET", "").strip() or secrets.token_urlsafe(32),
    same_site="lax",
    https_only=_env_bool("SESSION_HTTPS_ONLY", False),
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=_allowed_origins(),
    # Any localhost port is only trusted outside production (set APP_ENV=production on the server).
    allow_origin_regex=None if _is_production() else r"https?://(localhost|127\.0\.0\.1)(:\d+)?",
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "DELETE", "OPTIONS"],
    allow_headers=["Accept", "Content-Type"],
)
from starlette.middleware.gzip import GZipMiddleware

app.add_middleware(GZipMiddleware, minimum_size=1024)


_LINE_PATHS = ("/api/studio/generate", "/api/studio/revise", "/api/studio/regenerate-image", "/api/content-plan",
               "/api/video/")


@app.middleware("http")
async def _business_line_middleware(request: Request, call_next):
    """Generation requests made for one line of business (Create page selector) see the company narrowed to it.
    Only these paths: the profile and offers pages always read and save the whole company."""
    line = (request.headers.get("x-business-line") or "").strip()[:40]
    if not line or not request.url.path.startswith(_LINE_PATHS):
        return await call_next(request)
    token = db.ACTIVE_LINE.set(line)
    try:
        return await call_next(request)
    finally:
        db.ACTIVE_LINE.reset(token)


@app.middleware("http")
async def _timing_log_middleware(request: Request, call_next):
    import time

    t0 = time.perf_counter()
    response = await call_next(request)
    elapsed_ms = round((time.perf_counter() - t0) * 1000, 2)
    response.headers["X-Process-Time-Ms"] = str(elapsed_ms)
    if elapsed_ms > 2000 and request.url.path.startswith("/api/") and "/media" not in request.url.path:
        logger.warning("Slow request %s %s took %.1fs", request.method, request.url.path, elapsed_ms / 1000)
    if request.url.path.startswith("/api/"):
        response.headers.setdefault("ngrok-skip-browser-warning", "true")
    is_https = (
        request.url.scheme == "https"
        or request.headers.get("x-forwarded-proto", "").split(",")[0].strip().lower() == "https"
    )
    if is_https:
        raw_cookies = response.headers.getlist("set-cookie")
        if raw_cookies:
            updated = False
            new_cookies: list[str] = []
            for cookie in raw_cookies:
                if cookie.startswith("session=") and "; secure" not in cookie.lower():
                    cookie = f"{cookie}; Secure"
                    updated = True
                new_cookies.append(cookie)
            if updated:
                del response.headers["set-cookie"]
                for cookie in new_cookies:
                    response.headers.append("set-cookie", cookie)
    if elapsed_ms > 500:
        logger.info("SLOW %s %s -> %s (%.2f ms)", request.method, request.url.path, response.status_code, elapsed_ms)
    return response

_UNSAFE_METHODS = {"POST", "PUT", "PATCH", "DELETE"}


def _origin_allowed(request: Request, origin: str) -> bool:
    from urllib.parse import urlsplit

    try:
        parts = urlsplit(origin)
    except ValueError:
        return False
    if not parts.scheme or not parts.netloc:
        return False
    host_header = (request.headers.get("x-forwarded-host") or request.headers.get("host") or "").strip().lower()
    if parts.netloc.lower() == host_header:
        return True
    if not _is_production() and parts.scheme in ("http", "https") and parts.hostname in ("localhost", "127.0.0.1"):
        return True
    normalized = f"{parts.scheme}://{parts.netloc}".lower()
    return normalized in {o.lower() for o in _allowed_origins()}


@app.middleware("http")
async def csrf_origin_guard(request: Request, call_next):
    """CSRF defence for cookie-authenticated form/JSON posts: browsers always send Origin (or at least
    Referer) on cross-site POSTs, so a POST whose Origin is another site is rejected. Requests without
    either header (curl, server-to-server, tests) are not browser CSRF and are allowed."""
    if request.method in _UNSAFE_METHODS:
        origin = (request.headers.get("origin") or "").strip()
        if not origin or origin == "null":
            origin = (request.headers.get("referer") or "").strip() or origin
        if origin and (origin == "null" or not _origin_allowed(request, origin)):
            return JSONResponse({"ok": False, "message": "Cross-site request blocked."}, status_code=403)
    return await call_next(request)


# Simple in-process login throttle (per IP + email): stops password brute forcing on a demo server.
_LOGIN_FAILS: dict[str, list[float]] = {}
_LOGIN_WINDOW_S = 15 * 60
_LOGIN_MAX_FAILS = 8


def _login_key(request: Request, email: str) -> str:
    ip = request.client.host if request.client else "?"
    return f"{ip}|{email}"


def _login_blocked(key: str) -> bool:
    import time as _time

    now = _time.time()
    fails = [t for t in _LOGIN_FAILS.get(key, []) if now - t < _LOGIN_WINDOW_S]
    if fails:
        _LOGIN_FAILS[key] = fails
    else:
        _LOGIN_FAILS.pop(key, None)
    return len(fails) >= _LOGIN_MAX_FAILS


def _record_login_fail(key: str) -> None:
    import time as _time

    if len(_LOGIN_FAILS) > 10000:
        _LOGIN_FAILS.clear()
    _LOGIN_FAILS.setdefault(key, []).append(_time.time())


CREATE_LINKEDIN_URL = "/create?platform=linkedin"

# Client-facing wording for internal status codes (the history page must never show "Cancel_requested").
_JOB_STATUS_LABELS = {
    "QUEUED": "Queued",
    "CLAIMED": "Starting",
    "SUBMITTING": "Starting",
    "PROCESSING": "Generating",
    "DOWNLOADING": "Editing",
    "COMPOSING": "Finishing",
    "COMPLETED": "Ready",
    "FAILED": "Failed",
    "CANCEL_REQUESTED": "Cancelling…",
    "CANCELLED": "Cancelled",
    "EXPIRED": "Expired",
}
_PUBLICATION_STATUS_LABELS = {
    "PENDING": "Waiting",
    "UPLOADING": "Uploading",
    "PUBLISHING": "Publishing",
    "PUBLISHED": "Published",
    "UNCONFIRMED": "Not confirmed (check the platform)",
    "FAILED": "Failed",
}
_IMAGE_STATUS_LABELS = {
    "GENERATED": "Ready",
    "UPLOADED": "Ready",
    "PUBLISHING": "Publishing",
    "PUBLISHED": "Published",
    "PUBLISH_UNCONFIRMED": "Not confirmed (check LinkedIn)",
    "EXPIRED": "Expired",
    "DELETED": "Expired",
}


def _draft_platform_key(raw: str | None) -> str:
    """The history channel key for the channel an image post was made for (old drafts: LinkedIn)."""
    p = str(raw or "").strip().lower()
    if "facebook" in p:
        return "facebook_page"
    if "instagram" in p:
        return "instagram_reels"
    if "tiktok" in p:
        return "tiktok"
    if p == "x" or "twitter" in p:
        return "twitter_x"
    return "linkedin"


def _friendly_time(value: str | None) -> str:
    """'2026-12-11T10:22:33+00:00' -> '11 Dec 2026, 13:22 Riyadh' in the display time zone (DISPLAY_TIMEZONE,
    default Asia/Riyadh); stored times without a zone are UTC. Falls back to the raw value."""
    from datetime import UTC, datetime
    from zoneinfo import ZoneInfo

    raw = str(value or "").strip()
    if not raw:
        return ""
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return raw
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=UTC)
    tz_name = os.getenv("DISPLAY_TIMEZONE", "Asia/Riyadh").strip() or "Asia/Riyadh"
    try:
        local = dt.astimezone(ZoneInfo(tz_name))
        label = tz_name.split("/")[-1].replace("_", " ")
    except Exception:  # noqa: BLE001 - unknown zone or no tz data on the server
        local, label = dt.astimezone(UTC), "UTC"
    return f"{local.day} {local.strftime('%b %Y, %H:%M')} {label}"


def _job_status_label(status: str | None) -> str:
    raw = str(status or "").upper()
    return _JOB_STATUS_LABELS.get(raw, raw.replace("_", " ").capitalize())


def _back_to(request: Request) -> str:
    """Every LinkedIn image action happens in the unified /create workspace."""
    return CREATE_LINKEDIN_URL


def _worker_online() -> bool:
    try:
        from video.worker import worker_online

        return worker_online()
    except Exception:  # noqa: BLE001
        return False


def _draft_has_image(draft: dict | None) -> bool:
    if not draft:
        return False
    if draft.get("image_status") == temp_storage.STATUS_DELETED:
        return False
    key = (draft.get("image_key") or "").strip()
    if key:
        return temp_storage.get_storage().exists(key)
    path = (draft.get("image_path") or "").strip()
    return bool(path and Path(path).is_file())


def _load_draft_image_bytes(draft: dict | None) -> bytes | None:
    if not draft or draft.get("image_status") == temp_storage.STATUS_DELETED:
        return None
    key = (draft.get("image_key") or "").strip()
    if key:
        return temp_storage.get_storage().get_bytes(key)
    path = (draft.get("image_path") or "").strip()
    if path and Path(path).is_file():
        return Path(path).read_bytes()
    return None


def _store_draft_image(
    draft_id: int,
    company_id: int,
    png_bytes: bytes,
    report_json: str,
    *,
    image_prompt: str | None = None,
    image_format: str | None = None,
    visual_style: str | None = None,
    caption: str | None = None,
    alt_text: str | None = None,
    approved: int | None = None,
) -> None:
    db.update_draft(draft_id, company_id, image_status=temp_storage.STATUS_GENERATED)
    storage = temp_storage.get_storage()
    key = f"draft-{draft_id}-{secrets.token_hex(4)}.png"
    expires_at = temp_storage.compute_expiry_iso()
    stored_key = storage.put_bytes(key, png_bytes, expires_at=expires_at)
    local_p = storage.local_path(stored_key)
    db.update_draft(
        draft_id,
        company_id,
        caption=caption,
        alt_text=alt_text,
        approved=approved,
        image_prompt=image_prompt,
        image_format=image_format,
        visual_style=visual_style,
        image_key=stored_key,
        image_storage=storage.backend_name,
        image_status=temp_storage.STATUS_UPLOADED,
        image_expires_at=expires_at,
        image_path=str(local_p) if local_p else "",
        quality_report_json=report_json,
    )
    try:
        import storage as perm_storage

        perm_key = perm_storage.build_media_key(int(company_id), "image", "png")
        put_res = perm_storage.get_storage().put(perm_key, png_bytes, content_type="image/png")
        final_key = put_res.get("key") or perm_key
        existing_ci = db.find_content_item_by_ref(int(company_id), draft_id=int(draft_id))
        if existing_ci:
            db.update_content_item(
                int(existing_ci["id"]),
                int(company_id),
                caption=caption or existing_ci.get("caption") or "",
                media_key=final_key,
                content_type="image/png",
                size_bytes=len(png_bytes),
                status="draft",
            )
        else:
            db.create_content_item(
                int(company_id),
                kind="image",
                title=(caption or image_prompt or f"Image #{draft_id}")[:500],
                caption=caption or "",
                media_key=final_key,
                content_type="image/png",
                size_bytes=len(png_bytes),
                settings_json=json.dumps({"draft_id": int(draft_id)}),
                status="draft",
            )
    except Exception:
        logger.debug("Could not mirror draft %s to permanent storage", draft_id, exc_info=True)


def _flash(request: Request, message: str, kind: str = "error") -> None:
    request.session["flash"] = {"message": message, "kind": kind}


def _wants_json(request: Request) -> bool:
    return "application/json" in request.headers.get("accept", "")


def _page_result(
    request: Request,
    message: str,
    *,
    ok: bool,
    error_to: str,
    success_to: str,
    status_code: int = 400,
):
    if _wants_json(request):
        return JSONResponse({"ok": ok, "message": message}, status_code=200 if ok else status_code)
    if not ok and message:
        _flash(request, message)
    return RedirectResponse(success_to if ok else error_to, status_code=303)


def _publish_result(
    request: Request,
    message: str,
    *,
    ok: bool,
    status_code: int = 400,
    post_id: str = "",
):
    if _wants_json(request):
        body: dict[str, str | bool] = {"ok": ok, "message": message}
        if post_id:
            body["post_id"] = post_id
        if not ok and status_code == 401:
            body["login_url"] = "/login"
        return JSONResponse(body, status_code=200 if ok else status_code)
    _flash(request, message, "ok" if ok else "error")
    return RedirectResponse(_back_to(request), status_code=303)


def _pop_flash(request: Request) -> dict[str, str] | None:
    flash = request.session.pop("flash", None)
    return flash if isinstance(flash, dict) else None


def _company_id(request: Request) -> int | None:
    value = request.session.get("company_id")
    return int(value) if value else None


def _is_platform_company_id(company_id: Any) -> bool:
    try:
        c = db.get_company(int(company_id)) if company_id else None
    except (TypeError, ValueError):
        return False
    return bool(c) and (int(c.get("is_admin") or 0) == 1 or int(c.get("is_super_admin") or 0) == 1)


def _actor_from_user_session(request: Request) -> dict | None:
    uid = request.session.get("user_id") if hasattr(request, "session") else None
    if not uid:
        return None
    u = db.get_user_by_id(int(uid))
    if not u or not u.get("is_active", 1):
        return None
    role = str(u.get("role") or "member").lower()
    return {
        "id": int(u["company_id"]) if u.get("company_id") else None,
        "user_id": int(u["id"]),
        "email": u["email"],
        "company_name": u.get("name") or "Platform Super Admin",
        # Platform admin only: a client company's own company_admin is not a platform administrator.
        "is_admin": 1 if role == "super_admin" or (role == "company_admin" and _is_platform_company_id(u.get("company_id"))) else 0,
        "is_super_admin": 1 if role == "super_admin" else 0,
        "role": role,
        "must_change_password": bool(u.get("must_change_password")),
    }


def _scoped_creator_id(actor: dict | None) -> int | None:
    """Enforce per-user isolation for non-admin RBAC users; company_admin/super_admin see their company/platform."""
    if not actor or not actor.get("user_id"):
        return None
    role = str(actor.get("role") or "member").lower()
    if role in ("super_admin", "company_admin") or actor.get("is_super_admin") or actor.get("is_admin"):
        return None
    return int(actor["user_id"])


def _require_company(request: Request) -> dict | RedirectResponse:
    company_id = _company_id(request)
    if not company_id:
        actor = _actor_from_user_session(request)
        if actor is not None:
            return actor
        return RedirectResponse("/login", status_code=303)
    company = db.get_company(company_id)
    if company is None:
        request.session.clear()
        return RedirectResponse("/login", status_code=303)
    return company


_MUST_CHANGE_ALLOWED_PATHS = {
    "/api/auth/login",
    "/api/auth/logout",
    "/api/auth/force-change-password",
    "/api/auth/me",
    "/api/me",
    "/api/profile/password",
    "/api/health",
    "/health",
}


def _require_company_api(request: Request) -> dict | JSONResponse:
    company_id = _company_id(request)
    actor = _actor_from_user_session(request)
    if not company_id:
        if actor is not None:
            if actor.get("must_change_password") and request.url.path not in _MUST_CHANGE_ALLOWED_PATHS:
                return JSONResponse(
                    {"ok": False, "code": "MUST_CHANGE_PASSWORD", "message": "You must change your temporary password before continuing."},
                    status_code=403,
                )
            return actor
        return JSONResponse({"ok": False, "message": "Your session has expired. Sign in again."}, status_code=401)
    company = db.get_company(company_id)
    if company is None:
        request.session.clear()
        return JSONResponse({"ok": False, "message": "Your session has expired. Sign in again."}, status_code=401)
    # A suspended / rejected client loses access at once, including sessions opened before the suspension and
    # its team members' sessions (an admin working as the client keeps access to fix things).
    if (str(company.get("approval_status") or "") in ("suspended", "rejected")
            and not int(company.get("is_admin") or 0) and not request.session.get("impersonator_id")):
        request.session.clear()
        return JSONResponse({"ok": False, "code": "ACCOUNT_SUSPENDED",
                             "message": "This account is suspended. Contact your administrator."}, status_code=403)
    if actor is not None:
        merged = dict(company)
        merged["user_id"] = actor["user_id"]
        merged["role"] = actor["role"]
        merged["is_super_admin"] = actor["is_super_admin"]
        merged["must_change_password"] = actor["must_change_password"]
        if merged["must_change_password"] and request.url.path not in _MUST_CHANGE_ALLOWED_PATHS:
            return JSONResponse(
                {"ok": False, "code": "MUST_CHANGE_PASSWORD", "message": "You must change your temporary password before continuing."},
                status_code=403,
            )
        return merged
    return company


def _require_admin_api(request: Request) -> dict | JSONResponse:
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    if not company.get("is_admin"):
        return JSONResponse({"ok": False, "message": "Only your workspace admin can open Platform setup."}, status_code=403)
    return company


def _public_company(company: dict | None) -> dict | None:
    if company is None:
        return None
    out = {k: v for k, v in company.items() if k != "password_hash"}
    out["profile_extra"] = db.profile_extra(company)
    out["business_lines"] = db.business_lines(company)
    return out


def _spa_index_path() -> Path | None:
    candidate = FRONTEND_DIST / "index.html"
    return candidate if candidate.is_file() else None


def _spa_response() -> Response:
    index = _spa_index_path()
    if index is not None:
        return FileResponse(index, media_type="text/html")
    return HTMLResponse(
        "<h1>Frontend not built yet</h1><p>Run <code>npm install && npm run build</code> in <code>frontend/</code>.</p>",
        status_code=503,
    )


def _public_linkedin(conn: dict | None) -> dict | None:
    if not conn:
        return None
    return {
        "display_name": conn.get("display_name") or "",
        "member_sub": conn.get("member_sub") or "",
        "connected": bool(conn.get("access_token") and conn.get("member_sub")),
    }


class LoginPayload(BaseModel):
    email: str
    password: str


class RegisterPayload(BaseModel):
    email: str
    password: str
    company_name: str = ""
    what_they_do: str = ""
    audience: str = ""
    offer: str = ""
    proof: str = ""
    voice: str = "Professional"
    brand_colors: str = "#0B2436"
    website: str = ""
    username: str = ""
    contact_number: str = ""
    account_type: str = "company"
    otp_channel: str = "email"
    otp_verification_token: str = ""
    requested_tier: str = ""
    requested_period: str = ""


class OtpSendPayload(BaseModel):
    target: str
    channel: str = "email"
    purpose: str = "signup"


class OtpVerifyPayload(BaseModel):
    target: str
    channel: str = "email"
    code: str
    purpose: str = "signup"


class ForgotPasswordPayload(BaseModel):
    email: str


class ResetPasswordPayload(BaseModel):
    token: str
    password: str
    confirm_password: str


class ProfilePayload(BaseModel):
    company_name: str
    what_they_do: str
    audience: str
    offer: str
    proof: str
    voice: str
    brand_colors: str
    website: str = ""
    # D-01 extras
    business_type: str | None = None
    languages: list[str] | None = None
    objective: str | None = None
    blocked_wording: str | None = None  # one per line or comma separated
    business_lines: list[dict] | None = None  # [{id, name, description, services, audience, keywords}]


class ChangePasswordPayload(BaseModel):
    current_password: str
    new_password: str
    confirm_password: str


class StudioGeneratePayload(BaseModel):
    provider: str = generate.DEFAULT_PROVIDER
    model_openai: str = ""
    model_gemini: str = ""
    brief: str = ""
    content_language: str = "en"
    image_format: str = "square"
    visual_style: str = "auto"
    platform: str = "linkedin"
    price_choice: str = ""  # "brief" or "saved" after a price conflict was shown


# Caption guidance per platform for image posts (the image itself works on every platform).
_IMAGE_POST_PLATFORM_RULES: dict[str, str] = {
    "facebook_page": "Write it as a Facebook Page post: friendly hook, 2-4 short lines, a clear call to action, 3-6 hashtags.",
    "instagram_reels": "Write it as an Instagram caption: punchy first line, short lines with a few emojis, a call to action, 8-15 relevant hashtags (include local ones).",
    "tiktok": "Write it as a TikTok photo caption: one hook line, under 150 characters before hashtags, 3-6 hashtags.",
    "twitter_x": "Write it as one X (Twitter) post: under 260 characters in total including 1-2 hashtags, no links.",
}


class StudioApprovePayload(BaseModel):
    draft_id: int
    caption: str
    confirm_account: bool = False  # the person confirmed a connected account that looks like another business
    not_needed: list[str] = []  # F-02: facts the person marked as not needed in this version


class StudioDraftIdPayload(BaseModel):
    draft_id: int


class StudioRegeneratePayload(BaseModel):
    draft_id: int
    image_prompt: str = ""
    image_format: str = ""
    visual_style: str = ""


class AccountChoosePayload(BaseModel):
    choice_id: str
    include_instagram: bool = True


class AccountDisconnectPayload(BaseModel):
    platform: str


class IntegrationSavePayload(BaseModel):
    client_id: str
    client_secret: str = ""
    redirect_uri: str = ""
    extra: dict[str, str | bool | None] = {}


def _profile_values(
    company_name: str,
    what_they_do: str,
    audience: str,
    offer: str,
    proof: str,
    voice: str,
    brand_colors: str,
    website: str,
) -> dict[str, str] | str:
    fields = {
        "company_name": company_name.strip(),
        "what_they_do": what_they_do.strip(),
        "audience": audience.strip(),
        "offer": offer.strip(),
        "proof": proof.strip(),
        "voice": voice.strip(),
        "brand_colors": brand_colors.strip(),
        "website": website.strip(),
    }
    missing = [name for name, value in fields.items() if name != "website" and not value]
    if missing:
        return "Fill in every brand field except the website."
    site_error = _website_error(fields["website"])
    if site_error:
        return site_error
    return fields


def _repair_email_websites() -> None:
    """Older saves put an email in the website field ("https://abdulbais@blueledger.sa"), which videos then read
    out as "Visit https://abdulbais@blueledger.sa". Keep only the domain: https://blueledger.sa."""
    import re

    for table, key in (("companies", "id"), ("brand_kits", "company_id")):
        try:
            with db.session() as conn:
                rows = conn.execute(f"SELECT {key}, website FROM {table} WHERE website LIKE ?", ("%@%",)).fetchall()
                for rid, site in rows:
                    host = re.sub(r"^[a-z]+://", "", str(site or "").strip(), flags=re.I).split("@")[-1].strip("/ ")
                    fixed = f"https://{host}" if re.match(r"^[\w-]+(\.[\w-]+)+$", host) else ""
                    conn.execute(f"UPDATE {table} SET website = ? WHERE {key} = ?", (fixed, rid))
                    logger.warning("Website field in %s %s was an email (%s); now %r", table, rid, site, fixed)
        except Exception as exc:  # noqa: BLE001 - a table without these columns is skipped
            logger.warning("Website repair skipped for %s: %s", table, exc)


def _clean_business_lines(lines: list[dict]) -> list[dict]:
    import re
    import uuid

    out, seen = [], set()
    for item in lines[:12]:
        if not isinstance(item, dict):
            continue
        name = " ".join(str(item.get("name") or "").split())[:60]
        if not name:
            continue
        lid = re.sub(r"[^a-z0-9_-]", "", str(item.get("id") or "").lower())[:40] or uuid.uuid4().hex[:8]
        if lid in seen:
            lid = uuid.uuid4().hex[:8]
        seen.add(lid)
        out.append({"id": lid, "name": name,
                    **{k: " ".join(str(item.get(k) or "").split())[:600]
                       for k in ("description", "services", "audience", "keywords")}})
    return out


def _history_cost(j: dict) -> float:
    """Real spend when recorded; a failed or cancelled video with nothing recorded cost nothing (not the estimate)."""
    if j.get("actual_cost_usd") is not None:
        return float(j["actual_cost_usd"] or 0)
    if str(j.get("status") or "").lower() in ("failed", "cancelled", "canceled"):
        return 0.0
    return float(j.get("estimated_cost_usd") or 0)


def _website_error(website: str) -> str:
    """'' when the website is empty or looks like a web address; otherwise a plain message (an email address in
    this field ended up on captions and end cards as a broken link)."""
    import re

    w = (website or "").strip()
    if not w:
        return ""
    if "@" in w or " " in w or not re.match(r"^(https?://)?[\w-]+(\.[\w-]+)+(/\S*)?$", w, re.IGNORECASE):
        return "Enter the website as a web address, for example www.yourcompany.com (not an email address)."
    return ""


def _hash_password(password: str) -> str:
    return bcrypt.hashpw(password.encode(), bcrypt.gensalt()).decode()


def _check_password(password: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(password.encode(), hashed.encode())
    except ValueError:
        return False


@app.get("/health")
def health():
    db_ok = False
    try:
        db.count_companies()
        db_ok = True
    except Exception as exc:  # noqa: BLE001
        logger.warning("Health check DB error: %s", exc)
    storage = temp_storage.get_storage()
    cleanup_running = bool(_cleanup_task and not _cleanup_task.done())
    video_cleanup_running = bool(_video_cleanup_task and not _video_cleanup_task.done())
    from video.composer import ComposerMissingDependencyError, check_ffmpeg_available
    from video.storage import video_retention_hours

    try:
        check_ffmpeg_available()
        ffmpeg_ok = True
    except ComposerMissingDependencyError:
        ffmpeg_ok = False
    from versions import CURRENT_SCHEMA_VERSION, CURRENT_VERSION

    ok = db_ok and cleanup_running and video_cleanup_running
    return JSONResponse(
        {
            "status": "ok" if ok else "degraded",
            "version": CURRENT_VERSION,
            "schema_version": CURRENT_SCHEMA_VERSION,
            "db": db_ok,
            "temp_storage_backend": storage.backend_name,
            "image_retention_hours": temp_storage.retention_hours(),
            "cleanup_task_running": cleanup_running,
            "video_cleanup_task_running": video_cleanup_running,
            "video_retention_hours": video_retention_hours(),
            "ffmpeg_available": ffmpeg_ok,
            "video_worker_online": _worker_online(),
        },
        status_code=200 if ok else 503,
    )


@app.get("/api/health")
def api_health():
    db_ok = False
    try:
        db.count_companies()
        db_ok = True
    except Exception:
        db_ok = False
    from services.cache import redis_ping
    from storage import get_storage

    redis_ok = redis_ping()
    storage_ok = False
    storage_backend = "local"
    try:
        st = get_storage()
        storage_backend = getattr(st, "backend_name", "local")
        storage_ok = True
    except Exception:
        storage_ok = False
    ok = db_ok and storage_ok
    return JSONResponse(
        {
            "ok": ok,
            "db": db_ok,
            "redis": redis_ok,
            "storage": storage_ok,
            "storage_backend": storage_backend,
        },
        status_code=200 if ok else 503,
    )


@app.post("/api/jobs")
async def api_enqueue_job(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    body = await request.json()
    job_type = str(body.get("job_type") or "publish")
    payload = body.get("payload") if isinstance(body.get("payload"), dict) else {}
    from worker import enqueue_background_job

    rec = await enqueue_background_job(int(company["id"]), job_type, payload)
    return JSONResponse({"ok": True, "job_id": rec["id"], "job": rec}, status_code=202)


@app.get("/api/jobs/{job_id}")
def api_get_job(job_id: str, request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    job = db.get_bg_job(job_id, company_id=int(company["id"]))
    if not job:
        return JSONResponse({"ok": False, "message": "Job not found."}, status_code=404)
    return {"ok": True, "job": job}


@app.get("/api/jobs/{job_id}/events")
async def api_job_events(job_id: str, request: Request):
    from fastapi.responses import StreamingResponse

    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    cid = int(company["id"])
    initial = db.get_bg_job(job_id, company_id=cid)
    if not initial:
        return JSONResponse({"ok": False, "message": "Job not found."}, status_code=404)

    async def _stream():
        last_updated = ""
        for _ in range(30):
            if await request.is_disconnected():
                break
            cur = db.get_bg_job(job_id, company_id=cid)
            if not cur:
                break
            if cur.get("updated_at") != last_updated:
                last_updated = str(cur.get("updated_at") or "")
                yield f"data: {json.dumps(cur)}\n\n"
            if cur.get("status") in ("completed", "failed", "cancelled"):
                break
            await asyncio.sleep(0.5)

    return StreamingResponse(_stream(), media_type="text/event-stream")


@app.get("/assets/{asset_path:path}", include_in_schema=False)
def spa_assets(asset_path: str) -> Response:
    assets_root = (FRONTEND_DIST / "assets").resolve()
    candidate = (assets_root / asset_path).resolve()
    if not candidate.is_relative_to(assets_root) or not candidate.is_file():
        return Response(status_code=404)
    return FileResponse(candidate)


@app.get("/favicon.ico", include_in_schema=False)
def favicon() -> Response:
    """Pages declare an inline icon; this stops stray /favicon.ico requests logging 404 console errors."""
    return Response(status_code=204)


@app.get("/demo")
def demo_page() -> RedirectResponse:
    """Legacy static demo page was removed; send visitors to the real workspace."""
    return RedirectResponse("/create", status_code=303)


def _month_key_utc(value: str | None) -> str | None:
    """Return 'YYYY-MM' in UTC for an ISO timestamp, or None when unparseable."""
    from datetime import datetime, timezone

    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc)
    return f"{dt.year:04d}-{dt.month:02d}"


def _build_dashboard_data(company: dict) -> dict:
    from datetime import datetime, timezone
    from video import jobs as vjobs
    from video import platforms as content_platforms
    from video.platforms import VIDEO_PUBLISH_TARGETS, all_platforms
    from video.social import list_company_platforms

    drafts = db.list_drafts(company["id"], limit=200)
    video_jobs = vjobs.list_company_jobs(company["id"], limit=200)
    image_count = len(drafts)
    video_count = len(video_jobs)
    vplats = [p for p in list_company_platforms(company["id"]) if p.get("platform") in VIDEO_PUBLISH_TARGETS]
    connected_video_count = sum(1 for p in vplats if p.get("connected"))
    platforms_list = list(all_platforms())
    platform_labels = {p.key: p.display_name for p in platforms_list}

    with db.session() as conn:
        pub_rows = conn.execute(
            "SELECT job_id, platform, status, platform_post_url, published_at, created_at "
            "FROM video_publications WHERE company_id = ? ORDER BY id DESC",
            (company["id"],),
        ).fetchall()
        asset_rows = conn.execute(
            "SELECT job_id, asset_type FROM video_assets "
            "WHERE company_id = ? AND status = 'READY' ORDER BY id DESC",
            (company["id"],),
        ).fetchall()

    pubs_by_job: dict[int, list[dict]] = {}
    for row in pub_rows:
        pubs_by_job.setdefault(int(row["job_id"]), []).append(dict(row))

    assets_by_job: dict[int, set[str]] = {}
    for row in asset_rows:
        assets_by_job.setdefault(int(row["job_id"]), set()).add(str(row["asset_type"]))

    stats_map: dict[str, dict] = {
        p.key: {
            "key": p.key,
            "display_name": p.display_name,
            "created_count": 0,
            "uploaded_count": 0,
            "ready_count": 0,
        }
        for p in platforms_list
    }

    now_utc = datetime.now(timezone.utc)
    month_order: list[str] = []
    month_map: dict[str, dict] = {}
    for offset in range(11, -1, -1):
        total_months = now_utc.year * 12 + (now_utc.month - 1) - offset
        y, m0 = divmod(total_months, 12)
        m = m0 + 1
        mk = f"{y:04d}-{m:02d}"
        dt_first = datetime(y, m, 1, tzinfo=timezone.utc)
        month_order.append(mk)
        month_map[mk] = {
            "month_key": mk,
            "label": dt_first.strftime("%b"),
            "full_label": dt_first.strftime("%b %Y"),
            "created_count": 0,
            "uploaded_count": 0,
            "by_platform": {
                p.key: {"created_count": 0, "uploaded_count": 0} for p in platforms_list
            },
        }

    upload_records = []
    for d in drafts:
        raw = str(d.get("image_status") or "").upper()
        # Live on its channel: LinkedIn keeps a post id; Facebook, Instagram, X and TikTok record it in published_json.
        published = bool(d.get("linkedin_post_id")) or bool(db.draft_published(d))
        has_img = _draft_has_image(d)
        pk = _draft_platform_key(d.get("platform"))
        if pk not in stats_map:
            pk = "linkedin"
        stats_map[pk]["created_count"] += 1
        if published:
            stats_map[pk]["uploaded_count"] += 1
        elif has_img:
            stats_map[pk]["ready_count"] += 1

        mk = _month_key_utc(d.get("created_at"))
        if mk in month_map:
            month_map[mk]["created_count"] += 1
            month_map[mk]["by_platform"][pk]["created_count"] += 1
            if published:
                month_map[mk]["uploaded_count"] += 1
                month_map[mk]["by_platform"][pk]["uploaded_count"] += 1
        upload_records.append({
            "uid": f"img-{d['id']}",
            "id": d["id"],
            "kind": "image",
            "platform": pk,
            "platform_label": platform_labels.get(pk, "LinkedIn"),
            "title": f"{platform_labels.get(pk, 'LinkedIn')} image post #{d['id']}",
            "summary": (d.get("caption") or d.get("angle") or "")[:140],
            "uploaded": published,
            "status_label": "Published" if published else _IMAGE_STATUS_LABELS.get(raw, raw.replace("_", " ").capitalize() or "Ready"),
            "tone": "ok" if published else "",
            "created_at": str(d.get("created_at") or ""),
            "created_label": _friendly_time(d.get("created_at")),
            "media_url": f"/media/{d['id']}" if has_img else None,
            "post_url": None,
        })

    for j in video_jobs:
        raw_tp = str((j.get("settings") or {}).get("target_platform") or "facebook_page")
        resolved_p = content_platforms.get(raw_tp)
        tp = resolved_p.key if resolved_p else "facebook_page"
        status = str(j.get("status") or "").upper()
        kind_label = {"animated": "animated video", "talking_avatar": "presenter video"}.get(j.get("generation_mode"), "video")

        pubs = pubs_by_job.get(int(j["id"]), [])
        published_pubs = [p for p in pubs if str(p.get("status") or "").upper() == "PUBLISHED"]
        is_uploaded = bool(published_pubs)
        post_url = next((p.get("platform_post_url") for p in published_pubs if p.get("platform_post_url")), None)

        if tp in stats_map:
            stats_map[tp]["created_count"] += 1
            if not is_uploaded and status == "COMPLETED":
                stats_map[tp]["ready_count"] += 1
            vid_mk = _month_key_utc(j.get("created_at"))
            if vid_mk in month_map:
                month_map[vid_mk]["created_count"] += 1
                month_map[vid_mk]["by_platform"][tp]["created_count"] += 1

        for p in published_pubs:
            pub_p = content_platforms.get(str(p.get("platform") or ""))
            target_key = pub_p.key if pub_p else tp
            if target_key in stats_map:
                stats_map[target_key]["uploaded_count"] += 1
                pub_mk = _month_key_utc(p.get("published_at") or j.get("created_at"))
                if pub_mk in month_map:
                    month_map[pub_mk]["uploaded_count"] += 1
                    month_map[pub_mk]["by_platform"][target_key]["uploaded_count"] += 1

        job_assets = assets_by_job.get(int(j["id"]), set())
        media_url = None
        if status == "COMPLETED":
            if "composed_video" in job_assets:
                media_url = f"/api/video/jobs/{j['id']}/composed"
            elif "video" in job_assets:
                media_url = f"/api/video/jobs/{j['id']}/media"

        upload_records.append({
            "uid": f"vid-{j['id']}",
            "id": j["id"],
            "kind": "video",
            "platform": tp,
            "platform_label": platform_labels.get(tp, tp),
            "title": f"{platform_labels.get(tp, tp)} {kind_label} #{j['id']}",
            "summary": (j.get("prompt") or "")[:140],
            "uploaded": is_uploaded,
            "status_label": "Published" if is_uploaded else _job_status_label(status),
            "tone": "ok" if (is_uploaded or status == "COMPLETED") else ("err" if status in ("FAILED", "EXPIRED", "CANCELLED") else "warn"),
            "created_at": str(j.get("created_at") or ""),
            "created_label": _friendly_time(j.get("created_at")),
            "media_url": media_url,
            "post_url": post_url,
        })

    upload_records.sort(key=lambda item: item["created_at"], reverse=True)
    return {
        "company": _public_company(company),
        "linkedin": _public_linkedin(db.get_linkedin(company["id"])),
        "linkedin_ready": linkedin.configured(),
        "image_count": image_count,
        "video_count": video_count,
        "connected_video_count": connected_video_count,
        "video_channel_total": len(VIDEO_PUBLISH_TARGETS),
        "content_platforms": [p.to_dict() for p in platforms_list],
        "platform_stats": [stats_map[p.key] for p in platforms_list],
        "monthly_stats": [month_map[k] for k in month_order],
        "upload_records": upload_records[:30],
        "recent_items": upload_records[:5],
        "video_channels": vplats,
    }


def _build_history_data(company: dict, *, days: int = 30) -> dict:
    from datetime import datetime, timedelta, timezone
    from video import jobs as vjobs
    from video.platforms import all_platforms
    from video.social import list_job_publications

    if not company.get("id"):
        return {"videos": [], "images": [], "content_items": [], "days": days}
    cid = int(company["id"])
    creator_id = _scoped_creator_id(company)
    cutoff_iso = (
        (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat(timespec="seconds")
        if days and int(days) > 0
        else None
    )

    platform_labels = {p.key: p.display_name for p in all_platforms()}
    raw_videos = vjobs.list_company_jobs(cid, limit=30, created_by=creator_id, since_iso=cutoff_iso)
    video_items = []
    for j in raw_videos:
        settings = j.get("settings") or {}
        tp = str(settings.get("target_platform") or "facebook_page")
        assets = vjobs.list_job_assets(int(j["id"]), int(company["id"]))
        composed = next((a for a in assets if a["asset_type"] == "composed_video"), None)
        primary = composed or next((a for a in assets if a["asset_type"] == "video"), None)
        media_url = None
        if primary:
            media_url = f"/api/video/jobs/{j['id']}/composed" if primary["asset_type"] == "composed_video" else f"/api/video/jobs/{j['id']}/media"
        pubs = list_job_publications(int(j["id"]), int(company["id"]))
        if pubs:
            pub_summary = ", ".join(
                f"{platform_labels.get(p['platform'], p['platform'])}: "
                f"{_PUBLICATION_STATUS_LABELS.get(str(p['status']).upper(), str(p['status']).replace('_', ' ').capitalize())}"
                for p in pubs
            )
        else:
            pub_summary = "Not published"
        video_items.append({
            "id": j["id"],
            "generation_mode": j["generation_mode"],
            "target_platform": tp,
            "duration": settings.get("target_duration") or settings.get("duration"),
            "prompt": j.get("prompt") or "",
            "status": j["status"],
            "status_label": _job_status_label(j["status"]),
            "platform_label": platform_labels.get(tp, tp),
            "created_at": j["created_at"],
            "created_label": _friendly_time(j["created_at"]),
            "media_url": media_url,
            "publish_summary": pub_summary,
            "error_message": j.get("error_message"),
            "uses_credits": str(j.get("provider") or "") in ("fal", "openai_video"),
            "cost_usd": _history_cost(j) if str(j.get("provider") or "") in ("fal", "openai_video") else 0.0,
            "plan_credits": any("plan credits (CLI)" in str(n) and "not used" not in str(n) and "off:" not in str(n)
                                for n in settings.get("engine_notes") or []),
        })
    raw_drafts = db.list_drafts(cid, limit=30, created_by=creator_id, since_iso=cutoff_iso)
    image_items = []
    for d in raw_drafts:
        has_img = _draft_has_image(d)
        img_url = f"/media/{d['id']}" if has_img else None
        if d.get("linkedin_post_id") or d.get("published"):
            img_status = "Published"
        elif d.get("approved") and not d.get("approval_valid", True):
            img_status = "Edited after approval"
        else:
            raw_status = str(d.get("image_status") or "").upper()
            img_status = _IMAGE_STATUS_LABELS.get(raw_status, raw_status.replace("_", " ").capitalize() or "Ready")
        image_items.append({
            **d,
            "image_url": img_url,
            "status_label": img_status,
            "created_label": _friendly_time(d.get("created_at")),
        })

    # Merge new content_items + publications so Content History shows both legacy and new items
    seen_video_ids = {int(v["id"]) for v in video_items}
    seen_draft_ids = {int(d["id"]) for d in image_items}
    content_history_items: list[dict] = []
    try:
        ch = db.list_content_history(cid, page=1, per_page=50, days=days, created_by=creator_id)
        content_history_items = ch.get("items") or []
        for ci in content_history_items:
            meta: dict = {}
            try:
                meta = json.loads(ci.get("settings_json") or "{}")
            except Exception:
                meta = {}
            if meta.get("video_job_id") in seen_video_ids or meta.get("draft_id") in seen_draft_ids:
                continue
            pubs = ci.get("publications") or []
            pub_summary = ", ".join(
                f"{platform_labels.get(p['platform'], p['platform'])}: {p.get('status', '')}"
                for p in pubs
            ) if pubs else "Not published"
            media_url = f"/api/media/local/{ci['media_key']}" if ci.get("media_key") else None
            if ci.get("kind") == "image":
                image_items.append({
                    "id": f"ci-{ci['id']}",
                    "content_item_id": ci["id"],
                    "caption": ci.get("caption") or ci.get("title") or "",
                    "image_url": media_url,
                    "status_label": str(ci.get("status") or "draft").replace("_", " ").capitalize(),
                    "created_at": ci.get("created_at"),
                    "created_label": _friendly_time(ci.get("created_at")),
                    "publications": pubs,
                })
            else:
                video_items.append({
                    "id": f"ci-{ci['id']}",
                    "content_item_id": ci["id"],
                    "generation_mode": "content_item",
                    "target_platform": str(meta.get("target_platform") or "facebook_page"),
                    "duration": ci.get("duration_seconds"),
                    "prompt": ci.get("title") or ci.get("caption") or "",
                    "status": str(ci.get("status") or "COMPLETED").upper(),
                    "status_label": str(ci.get("status") or "completed").replace("_", " ").capitalize(),
                    "platform_label": platform_labels.get(str(meta.get("target_platform") or ""), "Content"),
                    "created_at": ci.get("created_at"),
                    "created_label": _friendly_time(ci.get("created_at")),
                    "media_url": media_url,
                    "publish_summary": pub_summary,
                    "publications": pubs,
                })
    except Exception:
        logger.debug("Could not merge content_items into _build_history_data", exc_info=True)

    if cutoff_iso:
        video_items = [v for v in video_items if str(v.get("created_at") or "") >= cutoff_iso]
        image_items = [im for im in image_items if str(im.get("created_at") or "") >= cutoff_iso]
        content_history_items = [ci for ci in content_history_items if str(ci.get("created_at") or "") >= cutoff_iso]

    return {"video_items": video_items, "image_items": image_items, "content_items": content_history_items, "window_days": int(days)}


def _build_studio_context_data(
    company: dict,
    platform: str = "linkedin",
    format_name: str = "image",
    draft_id: int | None = None,
) -> dict:
    from video import platforms as content_platforms
    from video.router import list_model_options

    draft = db.get_draft(int(draft_id), company["id"]) if draft_id else None
    connection = db.get_linkedin(company["id"])
    linkedin_page_name = ""
    try:
        from video.social import list_company_platforms

        for p in list_company_platforms(company["id"]):
            if p.get("platform") == "linkedin_organization" and p.get("connected"):
                linkedin_page_name = p.get("account_name") or "your company Page"
    except Exception:  # noqa: BLE001
        logger.exception("Could not load LinkedIn Page connection for company %s", company["id"])
    return {
        "company": _public_company(company),
        "draft": draft,
        "has_image": _draft_has_image(draft),
        "linkedin": _public_linkedin(connection),
        "linkedin_ready": linkedin.configured(),
        "openai_models": generate.models_for("openai"),
        "gemini_models": generate.models_for("gemini"),
        "linkedin_formats": list(LINKEDIN_FORMATS.values()),
        "visual_styles": list(VISUAL_STYLES.values()),
        "models": list_model_options(),
        "initial_platform": content_platforms.page_platform(platform),
        "content_platforms": [p.to_dict() for p in content_platforms.all_platforms()],
        "initial_format": "video" if format_name == "video" else "image",
        "linkedin_page_name": linkedin_page_name,
    }


@app.get("/api/me")
def api_me(request: Request):
    from services.entitlements import get_subscription_summary

    company_id = _company_id(request)
    company = db.get_company(company_id) if company_id else None
    actor = _actor_from_user_session(request)
    if company_id and company is None and actor is None:
        request.session.clear()
    flash = _pop_flash(request)
    sub = get_subscription_summary(int(company["id"])) if company else None
    logo_asset = db.get_active_brand_asset(int(company["id"]), "logo") if company else None
    is_super_admin = bool((actor or {}).get("is_super_admin") or (company or {}).get("is_super_admin"))
    is_admin = bool((company or {}).get("is_admin") or (actor or {}).get("is_admin") or is_super_admin)
    user_info = (
        {
            "id": actor.get("user_id"),
            "email": actor.get("email"),
            "name": actor.get("user_name"),
            "role": actor.get("user_role"),
        }
        if actor
        else None
    )
    return {
        "ok": True,
        "authenticated": (company is not None) or (actor is not None),
        "company": _public_company(company),
        "user": user_info,
        "is_admin": is_admin,
        "is_super_admin": is_super_admin,
        "must_change_password": bool((actor or {}).get("must_change_password")),
        "impersonating": bool(request.session.get("impersonator_id")),
        "impersonator_email": str(request.session.get("impersonator_email") or ""),
        "subscription": sub,
        "has_logo": bool(logo_asset),
        "logo_url": f"/api/profile/logo?v={logo_asset['id']}" if logo_asset else None,
        "theme_css": theme.theme_css(company),
        "theme_color": theme.theme_color(company),
        "flash": flash,
    }


class ContentPlanPayload(BaseModel):
    weeks: int = 2
    posts_per_week: int = 3
    goal: str = ""
    language: str = "en"
    channels: list[str] = []  # linkedin, facebook, instagram, x, tiktok (empty = all)
    balance: str = "balanced"  # offers | balanced | helpful
    avoid: list[str] = []  # titles already in the plan (used by Replace)
    count: int | None = None  # a single replacement topic


@app.post("/api/content-plan")
def api_content_plan(request: Request, payload: ContentPlanPayload):
    """A two-week plan of post topics from the business profile, saved offers and approved facts. Nothing is
    generated or charged until the user opens a topic and creates it."""
    from services.post_facts import language_rule

    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    full = db.get_company(int(company["id"])) or company
    n = int(payload.count) if payload.count else int(payload.weeks or 2) * int(payload.posts_per_week or 3)
    n = max(1, min(20, n))
    allowed = [c for c in payload.channels if c in ("linkedin", "facebook", "instagram", "x", "tiktok")] or [
        "linkedin", "facebook", "instagram", "x", "tiktok"]
    mix = {"offers": "Most topics promote the saved offers; a few are helpful tips.",
           "helpful": "Most topics are helpful tips, questions and stories; at most one in four promotes an offer.",
           }.get(payload.balance, "Balance offers with helpful tips, questions and stories.")
    system = (
        f"You plan social media for one business. Return JSON only: {{\"topics\": [...]}} with exactly {n} items. "
        f"Use only these channels: {', '.join(allowed)}. {mix} "
        "Every topic must rest on one saved offer or approved fact from the profile; put it in \"fact\". "
        "Each item: {\"title\": short topic, \"channel\": one of linkedin, facebook, instagram, x, tiktok, "
        "\"format\": image or video, \"angle\": offer, tip, question, story or proof, \"brief\": 2 to 3 "
        "sentences the user can create from, \"fact\": the saved offer or approved fact it relies on, or empty}. "
        "Topics must not repeat each other; mix offers with useful tips and questions; spread channels and formats. "
        "Use only prices, dates and claims that appear in the profile, offers or approved facts; invent none. "
        f"{language_rule(payload.language if payload.language in ('en', 'ar', 'both') else 'en')}"
    )
    user = generate._profile_block(full) + (f"\nGoal for this period: {payload.goal.strip()[:300]}" if payload.goal.strip() else "")
    if payload.avoid:
        user += "\nAlready planned (do not repeat these): " + "; ".join(str(a)[:120] for a in payload.avoid[:20])
    provider = "gemini" if os.getenv("GEMINI_API_KEY", "").strip() else "openai"
    try:
        data = generate._complete(provider, generate.resolve_model(provider, ""), system, user, 0.8)
    except generate.GenerationError as exc:
        return JSONResponse({"ok": False, "message": f"Could not plan topics right now: {exc}"}, status_code=502)
    seen: set[str] = set()
    topics = []
    for t in data.get("topics") or []:
        if not isinstance(t, dict):
            continue
        title = " ".join(str(t.get("title") or "").split())[:120]
        if not title or title.lower() in seen:
            continue
        seen.add(title.lower())
        channel = str(t.get("channel") or allowed[0]).lower()
        channel = channel if channel in allowed else allowed[0]
        if title.lower() in {str(a).lower() for a in payload.avoid}:
            continue
        topics.append({
            "title": title,
            "channel": channel,
            "format": "video" if str(t.get("format") or "").lower() == "video" else "image",
            "angle": str(t.get("angle") or "")[:20],
            "brief": " ".join(str(t.get("brief") or title).split())[:600],
            "fact": " ".join(str(t.get("fact") or "").split())[:200],
        })
    return {"ok": True, "topics": topics[:n]}


class OfferItem(BaseModel):
    name: str = ""
    price: str = ""
    valid_until: str = ""
    audience: str = ""
    call_to_action: str = ""
    details: str = ""
    line: str = ""  # business line id; empty = every line


class OffersPayload(BaseModel):
    offers: list[OfferItem] = []
    approved_facts: list[str] = []


class BusinessLinesPayload(BaseModel):
    business_lines: list[dict] = []


@app.get("/api/profile/business-lines")
def api_get_business_lines(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {"ok": True, "business_lines": db.business_lines(db.get_company(int(company["id"])))}


@app.put("/api/profile/business-lines")
def api_put_business_lines(request: Request, payload: BusinessLinesPayload):
    """Lines of business (finance advisory, zakat, tax...): each post, plan or video can be made for one of them."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    lines = _clean_business_lines(payload.business_lines)
    try:
        db.set_profile_extra(int(company["id"]), {"business_lines": lines})
    except Exception:
        logger.exception("Saving business lines failed")
        return JSONResponse({"ok": False, "message": "Could not save the business lines."}, status_code=500)
    return {"ok": True, "message": "Business lines saved.", "business_lines": lines}


class SuggestLinesPayload(BaseModel):
    save: bool = False  # True: save them when the company has no lines yet (right after sign-up)


def _suggest_business_lines(company: dict) -> list[dict]:
    """Splits the company's own description, services and offers into its lines of business (2 to 6)."""
    offers, _facts = db.company_offers(company)
    system = (
        "You split one company into its separate lines of business, so each line can get its own posts and videos. "
        "Use ONLY what the profile and offers say; invent no service. Return ONLY JSON "
        '{"business_lines":[{"name":"...","keywords":"...","description":"...","services":"...","audience":"..."}]}. '
        "2 to 6 lines; a company with a single activity gets 1. name: 2 to 4 words. keywords: topics it covers, comma "
        "separated. description: one sentence in the company's voice. services: the services of this line, comma "
        "separated. audience: who buys this line (empty if the profile does not say). Same language as the profile."
    )
    user = generate._profile_block(company)
    if offers:
        user += "\nSaved offers: " + "; ".join(str(o.get("name") or "") for o in offers[:20])
    provider = "gemini" if os.getenv("GEMINI_API_KEY", "").strip() else "openai"
    data = generate._complete(provider, generate.resolve_model(provider, ""), system, user, 0.3)
    return _clean_business_lines([x for x in data.get("business_lines") or [] if isinstance(x, dict)])


@app.post("/api/profile/business-lines/suggest")
def api_suggest_business_lines(request: Request, payload: SuggestLinesPayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    full = db.get_company(int(company["id"])) or company
    try:
        lines = _suggest_business_lines(full)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Business line suggestion failed: %s", exc)
        return JSONResponse({"ok": False, "message": "Could not suggest business lines right now. Try again."},
                            status_code=502)
    saved = False
    if payload.save and lines and not db.business_lines(full):
        db.set_profile_extra(int(company["id"]), {"business_lines": lines})
        saved = True
    return {"ok": True, "business_lines": lines, "saved": saved}


@app.get("/api/profile/offers")
def api_get_offers(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    offers, facts = db.company_offers(db.get_company(int(company["id"])))
    return {"ok": True, "offers": offers, "approved_facts": facts}


@app.put("/api/profile/offers")
def api_put_offers(request: Request, payload: OffersPayload):
    """Services and offers as separate fields (name, price, valid until, audience, call to action) plus approved
    facts: posts and videos reuse them exactly instead of reading one free-text box."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    offers = []
    for o in payload.offers[:30]:
        item = {k: " ".join(str(v or "").split())[:300] for k, v in o.model_dump().items()}
        if item["name"]:
            offers.append(item)
    facts = [" ".join(f.split())[:300] for f in payload.approved_facts[:40] if f.strip()]
    try:
        db.set_company_offers(int(company["id"]), offers, facts)
    except Exception:
        logger.exception("Saving offers failed")
        return JSONResponse({"ok": False, "message": "Could not save the offers. Run the database update first."},
                            status_code=500)
    return {"ok": True, "message": "Offers and approved facts saved.", "offers": offers, "approved_facts": facts}


@app.get("/api/profile/logo")
def api_profile_logo(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    asset = db.get_active_brand_asset(int(company["id"]), "logo")
    if not asset:
        return JSONResponse({"ok": False, "message": "No logo uploaded."}, status_code=404)
    p = Path(str(asset.get("storage_key") or ""))
    if not p.is_file():
        p = Path(__file__).resolve().parent / p
    if not p.is_file():
        return JSONResponse({"ok": False, "message": "Logo file not found."}, status_code=404)
    try:
        import io
        from PIL import Image

        with Image.open(p) as im:
            rgba = im.convert("RGBA")
            # Strip near-white background pixels so logos render transparently in light & dark UI
            px = rgba.getdata()
            out_px = []
            for r, g, b, a in px:
                if a > 0 and r >= 220 and g >= 220 and b >= 220:
                    out_px.append((r, g, b, 0))
                else:
                    out_px.append((r, g, b, a))
            rgba.putdata(out_px)
            buf = io.BytesIO()
            rgba.save(buf, format="PNG")
            return Response(content=buf.getvalue(), media_type="image/png")
    except Exception:
        return FileResponse(p, media_type=str(asset.get("content_type") or "image/png"))


@app.get("/api/dashboard")
def api_dashboard(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {"ok": True, **_build_dashboard_data(company)}


@app.get("/api/settings/x-mode")
def api_get_x_mode(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {"ok": True, **db.get_company_x_mode(int(company["id"]))}


@app.post("/api/settings/x-mode")
async def api_set_x_mode(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    body = await request.json()
    x_mode = str(body.get("x_mode") or "share")
    allow_x_links = body.get("allow_x_links")
    res = db.set_company_x_mode(
        int(company["id"]),
        x_mode,
        allow_x_links=bool(allow_x_links) if allow_x_links is not None else None,
    )
    return {"ok": True, **res}


@app.post("/api/social/share-intent")
async def api_social_share_intent(request: Request):
    from urllib.parse import urlencode

    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    body = await request.json()
    platform = str(body.get("platform") or "twitter_x").strip().lower()
    caption = str(body.get("caption") or "").strip()
    url = str(body.get("url") or "").strip()
    cfg = db.get_company_x_mode(int(company["id"]))

    if platform in ("twitter_x", "x"):
        params = {"text": caption}
        if url and cfg.get("allow_x_links", True):
            params["url"] = url
        share_url = f"https://x.com/intent/post?{urlencode(params)}"
        tip = "Download the media first, then attach it inside X after the post window opens."
    elif platform in ("facebook", "facebook_page"):
        params = {"quote": caption}
        if url:
            params["u"] = url
        share_url = f"https://www.facebook.com/sharer/sharer.php?{urlencode(params)}"
        tip = "Copy your caption and download your media to post on your Facebook Page."
    elif platform in ("linkedin", "linkedin_organization"):
        params = {"text": caption}
        share_url = f"https://www.linkedin.com/feed/?shareActive=true&{urlencode(params)}"
        tip = "Copy your caption and download your media to attach it on LinkedIn."
    else:
        return JSONResponse({"ok": False, "message": f"Unsupported share platform: {platform}"}, status_code=400)

    return {
        "ok": True,
        "platform": platform,
        "share_url": share_url,
        "x_mode": cfg.get("x_mode", "share"),
        "manual_tip": tip,
    }


@app.post("/api/social/mark-published-manually")
async def api_mark_published_manually(request: Request):
    from datetime import datetime, timezone

    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    body = await request.json()
    platform = str(body.get("platform") or "twitter_x").strip().lower()
    external_url = str(body.get("external_url") or "").strip() or None
    content_item_id = body.get("content_item_id")
    caption = str(body.get("caption") or "").strip()
    title = str(body.get("title") or "Manual post").strip()
    cid = int(company["id"])

    if not content_item_id:
        content_item_id = db.create_content_item(
            cid,
            kind=str(body.get("kind") or "video"),
            title=title[:500],
            caption=caption,
            status="published_manually",
        )
    else:
        db.update_content_item(int(content_item_id), cid, status="published_manually")

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    pub_id = db.record_publication(
        cid,
        int(content_item_id),
        platform=platform,
        status="published_manually",
        external_url=external_url,
        published_at=now,
    )
    return {"ok": True, "publication_id": pub_id, "content_item_id": int(content_item_id), "status": "published_manually"}


@app.post("/api/social/x-publish")
async def api_x_dual_engine_publish(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    body = await request.json()
    cid = int(company["id"])
    caption = str(body.get("caption") or "").strip()
    requested_engine = body.get("engine")
    idempotency_key = body.get("idempotency_key")
    job_id = body.get("job_id")
    video_path = None
    if job_id is None:
        return JSONResponse({"ok": False, "message": "Publish from an approved video."}, status_code=400)
    if job_id is not None:
        from video import jobs as vjobs
        from video.storage import get_video_storage

        job = vjobs.get_job_for_company(int(job_id), cid)
        if not job:
            return JSONResponse({"ok": False, "message": "Video job not found."}, status_code=404)
        if not vjobs.job_approval_valid(job, caption):
            return JSONResponse({"ok": False, "message": "Approve this video and caption before publishing."},
                                status_code=409)
        assets = vjobs.list_job_assets(int(job_id), cid)
        primary = next((a for a in assets if a.get("asset_type") == "composed_video"), None) or next(
            (a for a in assets if a.get("asset_type") == "video"), None
        )
        if primary and primary.get("storage_key"):
            lp = get_video_storage().resolve_existing(str(primary["storage_key"]))
            if lp is not None and lp.is_file():
                video_path = str(lp)

    from video.social.x_router import publish_x_via_router

    res = publish_x_via_router(
        company_id=cid,
        user_id=company.get("user_id"),
        caption=caption,
        video_path=video_path,
        requested_engine=requested_engine,
        idempotency_key=idempotency_key,
    )
    return JSONResponse(res, status_code=200 if res.get("ok") else 400)


@app.get("/api/history")
def api_history(request: Request, days: int = 30):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {"ok": True, **_build_history_data(company, days=days)}


@app.get("/api/content-history")
def api_content_history(
    request: Request,
    page: int = 1,
    per_page: int = 25,
    date_from: str | None = None,
    date_to: str | None = None,
    days: int = 30,
    platform: str | None = None,
    status: str | None = None,
    created_by: int | None = None,
    q: str | None = None,
):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    if not company.get("id"):
        return {"ok": True, "items": [], "total": 0, "page": page, "per_page": per_page}
    forced_creator = _scoped_creator_id(company)
    effective_creator = forced_creator if forced_creator is not None else (
        created_by if (company.get("is_admin") or company.get("is_super_admin")) else None
    )
    result = db.list_content_history(
        int(company["id"]),
        page=page,
        per_page=per_page,
        date_from=date_from,
        date_to=date_to,
        days=days,
        platform=platform,
        status=status,
        created_by=effective_creator,
        q=q,
    )
    return {"ok": True, **result}


@app.get("/api/media/local/{key:path}")
def api_media_local(key: str, request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from storage import get_storage

    norm = key.replace("\\", "/").lstrip("/")
    expected_prefix = f"company_{int(company['id'])}/"
    if not norm.startswith(expected_prefix) and not bool(company.get("is_super_admin")):
        return JSONResponse({"ok": False, "message": "Forbidden."}, status_code=403)
    backend = get_storage()
    if not backend.exists(norm):
        return JSONResponse({"ok": False, "message": "Media not found."}, status_code=404)
    local = backend.local_path(norm) if hasattr(backend, "local_path") else None
    if local is not None and local.exists():
        return FileResponse(local)
    data = backend.read_bytes(norm)
    return Response(content=data, media_type="application/octet-stream")


@app.delete("/api/history/images/{draft_id}")
def api_delete_history_image(draft_id: int, request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    creator_id = _scoped_creator_id(company)
    draft = db.get_draft(draft_id, company["id"], created_by=creator_id)
    if draft is None:
        return JSONResponse({"ok": False, "message": "Photo post not found."}, status_code=404)
    if str(draft.get("image_status") or "").upper() == temp_storage.STATUS_PUBLISHING:
        return JSONResponse(
            {"ok": False, "message": "This post is currently publishing. Try again in a moment."},
            status_code=409,
        )
    if draft.get("image_key"):
        try:
            temp_storage.get_storage().delete(draft["image_key"])
        except Exception:  # noqa: BLE001
            logger.warning("Could not delete temp image file for draft %s", draft_id)
    db.delete_draft(draft_id, company["id"])
    return {"ok": True, "deleted_id": draft_id}


@app.delete("/api/history/videos/{job_id}")
def api_delete_history_video(job_id: int, request: Request):
    from video import jobs as vjobs
    from video.storage import ACTIVE_JOB_STATES, get_video_storage

    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    creator_id = _scoped_creator_id(company)
    job = vjobs.get_job_for_company(job_id, company["id"], created_by=creator_id)
    if job is None:
        return JSONResponse({"ok": False, "message": "Video not found."}, status_code=404)
    if job.get("status") in ACTIVE_JOB_STATES:
        return JSONResponse(
            {"ok": False, "message": "Wait for this video to finish processing before deleting."},
            status_code=409,
        )
    try:
        get_video_storage().delete_job_dir(job_id)
    except Exception:  # noqa: BLE001
        logger.warning("Could not delete temp video dir for job %s", job_id)
    vjobs.delete_video_job(job_id, company["id"])
    return {"ok": True, "deleted_id": job_id}


@app.get("/api/studio/context")
def api_studio_context(
    request: Request,
    platform: str = "linkedin",
    format: str = "image",  # noqa: A002
    draft_id: int | None = None,
):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {
        "ok": True,
        **_build_studio_context_data(company, platform, format, draft_id=draft_id),
        "flash": _pop_flash(request),
    }


@app.get("/")
def home() -> Response:
    return _spa_response()


@app.get("/create")
def create_content_page() -> Response:
    return _spa_response()


class BrandKitPayload(BaseModel):
    display_name: str = ""
    primary_colour: str = "#16325C"
    secondary_colour: str = "#0F8B8D"
    website: str = ""
    email: str = ""
    phone: str = ""
    cta_text: str = ""


def _public_brand_kit(kit: dict) -> dict:
    from urllib.parse import quote

    has_orig = bool(kit.get("logo_path"))
    has_light = bool(kit.get("logo_light_path"))
    has_dark = bool(kit.get("logo_dark_path"))
    stamp = quote(str(kit.get("updated_at") or "1"), safe="")
    return {
        "company_id": kit.get("company_id"),
        "display_name": kit.get("display_name") or "",
        "primary_colour": kit.get("primary_colour") or "#16325C",
        "secondary_colour": kit.get("secondary_colour") or "#0F8B8D",
        "website": kit.get("website") or "",
        "email": kit.get("email") or "",
        "phone": kit.get("phone") or "",
        "cta_text": kit.get("cta_text") or "",
        "has_logo": has_orig,
        "logo_url": f"/api/brand/logo/original?v={stamp}" if has_orig else None,
        "logo_light_url": f"/api/brand/logo/light?v={stamp}" if has_light else (f"/api/brand/logo/original?v={stamp}" if has_orig else None),
        "logo_dark_url": f"/api/brand/logo/dark?v={stamp}" if has_dark else (f"/api/brand/logo/original?v={stamp}" if has_orig else None),
        "updated_at": kit.get("updated_at") or "",
    }


@app.get("/api/brand")
def api_brand_get(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    kit = db.get_brand_kit(int(company["id"]))
    return {"ok": True, "brand_kit": _public_brand_kit(kit)}


@app.put("/api/brand")
def api_brand_put(request: Request, payload: BrandKitPayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    site_error = _website_error(payload.website)
    if site_error:
        return JSONResponse({"ok": False, "message": site_error}, status_code=400)
    kit = db.upsert_brand_kit(
        int(company["id"]),
        display_name=payload.display_name,
        primary_colour=payload.primary_colour,
        secondary_colour=payload.secondary_colour,
        website=payload.website,
        email=payload.email,
        phone=payload.phone,
        cta_text=payload.cta_text,
    )
    return {"ok": True, "message": "Brand kit saved.", "brand_kit": _public_brand_kit(kit)}


@app.post("/api/brand/logo")
async def api_brand_logo_upload(request: Request, logo: UploadFile = File(...)):
    from services import brand_kit_service

    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    raw = await logo.read(brand_kit_service.MAX_LOGO_BYTES + 1)
    try:
        kit = await run_in_threadpool(brand_kit_service.process_and_save_logo, int(company["id"]), raw)
    except brand_kit_service.BrandLogoError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "message": "Brand logo uploaded.", "brand_kit": _public_brand_kit(kit)}


@app.get("/api/brand/logo/{variant}")
def api_brand_logo_get(request: Request, variant: str):
    from services import brand_kit_service

    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    if variant not in ("original", "light", "dark"):
        return JSONResponse({"ok": False, "message": "Invalid variant."}, status_code=400)
    resolved = brand_kit_service.get_brand_logo_file(int(company["id"]), variant)
    if resolved is None:
        return JSONResponse({"ok": False, "message": "Logo not found."}, status_code=404)
    path, media_type = resolved
    return FileResponse(path, media_type=media_type, headers={"Cache-Control": "private, max-age=300"})


@app.get("/dashboard")
def dashboard_page() -> Response:
    return _spa_response()


@app.get("/history")
def history_page() -> Response:
    return _spa_response()


@app.get("/calendar")
@app.get("/notifications")
def calendar_page() -> Response:
    return _spa_response()


@app.get("/accounts")
def accounts_page() -> Response:
    return _spa_response()


@app.get("/admin")
def admin_page() -> Response:
    return _spa_response()


@app.get("/terms")
@app.get("/privacy")
@app.get("/help")
@app.get("/support")
def public_info_page(request: Request):
    """Terms, privacy notice, help and support, in English and Arabic, open without signing in."""
    from services.public_pages import render

    return HTMLResponse(render(request.url.path.strip("/")))


@app.get("/login")
def login_page() -> Response:
    return _spa_response()


def _do_login(request: Request, email: str, password: str) -> tuple[bool, int, str, str]:
    email_clean = email.strip().lower()
    throttle_key = _login_key(request, email_clean)
    if _login_blocked(throttle_key):
        return False, 429, "Too many failed attempts. Wait 15 minutes and try again.", "/login"
    user_row = db.get_user_by_email(email_clean)
    if user_row is not None:
        if not _check_password(password, user_row["password_hash"]):
            _record_login_fail(throttle_key)
            return False, 400, "That email/username and password do not match.", "/login"
        if not user_row.get("is_active", 1):
            return False, 403, "Account is suspended.", "/login"
        if user_row.get("company_id"):
            linked = db.get_company(int(user_row["company_id"])) or {}
            if str(linked.get("approval_status") or "") in ("suspended", "rejected") and not int(linked.get("is_admin") or 0):
                return False, 403, "This company account is suspended. Contact your administrator.", "/login"
        _LOGIN_FAILS.pop(throttle_key, None)
        role = str(user_row.get("role") or "member").lower()
        default_dest = "/admin" if role == "super_admin" or (
            role == "company_admin" and _is_platform_company_id(user_row.get("company_id"))) else "/dashboard"
        request.session.clear()
        request.session["user_id"] = int(user_row["id"])
        request.session["user_role"] = role
        if user_row.get("company_id"):
            request.session["company_id"] = int(user_row["company_id"])
        if user_row.get("must_change_password"):
            request.session["must_change_password"] = True
        return True, 200, "Logged in.", default_dest

    record = db.get_company_by_login(email_clean)
    if record is None or not _check_password(password, record["password_hash"]):
        _record_login_fail(throttle_key)
        return False, 400, "That email/username and password do not match.", "/login"
    approval = str(record.get("approval_status") or "approved").lower()
    if approval in ("rejected", "suspended"):
        reason = str(record.get("suspension_reason") or "").strip()
        msg = f"Account is {approval}. {reason}".strip()
        return False, 403, msg, "/login"
    _LOGIN_FAILS.pop(throttle_key, None)
    after_login = str(request.session.get("after_login") or "")
    default_dest = "/admin" if int(record.get("is_admin") or 0) == 1 and not after_login else "/dashboard"
    success_to = after_login if after_login in _AFTER_LOGIN_ALLOWED else default_dest
    # Fresh session on login (prevents session fixation carrying over pre-login state).
    request.session.clear()
    request.session["company_id"] = record["id"]
    return True, 200, "Logged in.", success_to


@app.post("/login")
def login(request: Request, email: str = Form(), password: str = Form()):
    ok, status_code, msg, target = _do_login(request, email, password)
    if ok:
        from services import governance as _gov

        subj = ("user", int(request.session["user_id"])) if request.session.get("user_id") else (
            ("company", int(request.session["company_id"])) if request.session.get("company_id") else None)
        if subj and _gov.two_factor_enabled(*subj):
            # Form login cannot ask for the authenticator code: never let it skip two-factor.
            request.session.clear()
            ok, status_code, msg = False, 403, "Two-factor is on for this account. Sign in from the app login page."
    return _page_result(request, msg, ok=ok, error_to="/login", success_to=target, status_code=status_code)


@app.post("/api/auth/login")
def api_login(request: Request, payload: LoginPayload):
    from services.rbac import check_rate_limit, clear_failed_attempts, client_ip, is_locked, record_failed_attempt

    ip = client_ip(request)
    email_norm = (payload.email or "").strip().lower()
    if not check_rate_limit(f"login:{ip}:{email_norm}", limit=5, window_seconds=60):
        return JSONResponse({"ok": False, "message": "Too many login attempts. Please wait a minute and try again."}, status_code=429)
    user_rec = db.get_user_by_email(email_norm)
    if user_rec and is_locked(user_rec):
        return JSONResponse({"ok": False, "message": "Account temporarily locked due to too many failed attempts. Try again in 15 minutes."}, status_code=429)

    ok, status_code, msg, target = _do_login(request, payload.email, payload.password)
    if not ok:
        if user_rec:
            record_failed_attempt(int(user_rec["id"]), int(user_rec.get("failed_logins") or 0))
        return JSONResponse({"ok": False, "message": msg}, status_code=status_code)
    if user_rec:
        clear_failed_attempts(int(user_rec["id"]))
    # Two-factor authentication: hold the new session until the authenticator code is verified.
    from services import governance as _gov

    subject = ("user", int(request.session["user_id"])) if request.session.get("user_id") else (
        ("company", int(request.session["company_id"])) if request.session.get("company_id") else None)
    if subject and _gov.two_factor_enabled(*subject):
        import time as _time

        snapshot = dict(request.session)
        request.session.clear()
        request.session["pending_2fa"] = {"subject": list(subject), "snapshot": snapshot, "ts": _time.time(),
                                          "redirect": target, "msg": msg}
        return {"ok": True, "two_factor_required": True,
                "message": "Enter the 6-digit code from your authenticator app."}
    return _login_success_payload(request, user_rec, msg, target)


def _login_success_payload(request: Request, user_rec: dict | None, msg: str, target: str) -> dict:
    company = db.get_company(_company_id(request) or 0) or _actor_from_user_session(request)
    from services.entitlements import get_subscription_summary
    sub = get_subscription_summary(int(company["id"])) if (company and _company_id(request)) else None
    logo_asset = db.get_active_brand_asset(int(company["id"]), "logo") if (company and _company_id(request)) else None
    user_role = str((user_rec or {}).get("role") or "").lower()
    is_super = bool((company or {}).get("is_super_admin")) or user_role == "super_admin"
    return {
        "ok": True,
        "message": msg,
        "redirect_to": target,
        "company": _public_company(company) if _company_id(request) else company,
        "user": (
            {
                "id": user_rec["id"],
                "email": user_rec["email"],
                "name": user_rec.get("name"),
                "role": user_rec.get("role"),
            }
            if user_rec
            else None
        ),
        "is_admin": bool((company or {}).get("is_admin") or is_super),
        "is_super_admin": is_super,
        "must_change_password": bool((user_rec or {}).get("must_change_password")),
        "impersonating": bool(request.session.get("impersonator_id")),
        "subscription": sub,
        "has_logo": bool(logo_asset),
        "logo_url": f"/api/profile/logo?v={logo_asset['id']}" if logo_asset else None,
        "theme_css": theme.theme_css(company) if _company_id(request) else "",
        "theme_color": theme.theme_color(company) if _company_id(request) else "#80602F",
    }


class TwoFactorCodePayload(BaseModel):
    code: str


@app.post("/api/auth/2fa/verify")
def api_auth_2fa_verify(request: Request, payload: TwoFactorCodePayload):
    """Second login step: check the TOTP / backup code and restore the held session."""
    import time as _time

    from services import governance as _gov
    from services.rbac import check_rate_limit, client_ip

    pending = request.session.get("pending_2fa") or {}
    subject = pending.get("subject")
    if not subject or _time.time() - float(pending.get("ts") or 0) > 300:
        request.session.pop("pending_2fa", None)
        return JSONResponse({"ok": False, "message": "Your sign-in expired. Enter your password again."}, status_code=401)
    if not check_rate_limit(f"2fa:{client_ip(request)}:{subject[0]}:{subject[1]}", limit=6, window_seconds=60):
        return JSONResponse({"ok": False, "message": "Too many codes tried. Wait a minute."}, status_code=429)
    if not _gov.verify_two_factor(str(subject[0]), int(subject[1]), payload.code):
        return JSONResponse({"ok": False, "message": "That code is not right. Try the newest code."}, status_code=400)
    snapshot = dict(pending.get("snapshot") or {})
    request.session.clear()
    request.session.update(snapshot)
    user_rec = db.get_user_by_id(int(subject[1])) if subject[0] == "user" else None
    return _login_success_payload(request, user_rec, str(pending.get("msg") or "Logged in."),
                                  str(pending.get("redirect") or "/dashboard"))


def _security_2fa_subject(request: Request) -> tuple[str, int, str] | None:
    import time as _time

    acc = request.session.get("security_2fa_access") or {}
    subj = acc.get("subject")
    if not subj or len(subj) != 2 or _time.time() - float(acc.get("ts") or 0) > 600:
        request.session.pop("security_2fa_access", None)
        return None
    return str(subj[0]), int(subj[1]), str(acc.get("label") or "")


@app.post("/api/auth/2fa/security-access")
def api_auth_2fa_security_access(request: Request, payload: LoginPayload):
    """Verify system password on the login page to open the 2FA Security panel without signing into the workspace."""
    import time as _time

    from services import governance as _gov
    from services.rbac import check_rate_limit, clear_failed_attempts, client_ip, is_locked, record_failed_attempt

    ip = client_ip(request)
    email_norm = (payload.email or "").strip().lower()
    if not check_rate_limit(f"login:{ip}:{email_norm}", limit=5, window_seconds=60):
        return JSONResponse({"ok": False, "message": "Too many attempts. Please wait a minute and try again."}, status_code=429)
    user_rec = db.get_user_by_email(email_norm)
    if user_rec and is_locked(user_rec):
        return JSONResponse({"ok": False, "message": "Account temporarily locked. Try again in 15 minutes."}, status_code=429)

    ok, status_code, msg, _target = _do_login(request, payload.email, payload.password)
    if not ok:
        if user_rec:
            record_failed_attempt(int(user_rec["id"]), int(user_rec.get("failed_logins") or 0))
        return JSONResponse({"ok": False, "message": msg}, status_code=status_code)
    if user_rec:
        clear_failed_attempts(int(user_rec["id"]))

    subj = ("user", int(request.session["user_id"])) if request.session.get("user_id") else (
        ("company", int(request.session["company_id"])) if request.session.get("company_id") else None
    )
    request.session.clear()
    if not subj:
        return JSONResponse({"ok": False, "message": "Could not identify account."}, status_code=400)
    request.session["security_2fa_access"] = {"subject": list(subj), "label": email_norm, "ts": _time.time()}
    return {"ok": True, "email": email_norm, **_gov.two_factor_status(*subj)}


@app.post("/api/auth/2fa/security-setup")
def api_auth_2fa_security_setup(request: Request):
    from services import governance as _gov

    subj = _security_2fa_subject(request)
    if not subj:
        return JSONResponse({"ok": False, "message": "Session expired. Enter your email and system password again."}, status_code=401)
    st, sid, label = subj
    if _gov.two_factor_enabled(st, sid):
        return JSONResponse({"ok": False, "message": "Two-factor is already on. Turn it off first to reset it."}, status_code=400)
    return {"ok": True, **_gov.start_two_factor_setup(st, sid, label)}


@app.post("/api/auth/2fa/security-confirm")
def api_auth_2fa_security_confirm(request: Request, payload: TwoFactorCodePayload):
    from services import governance as _gov

    subj = _security_2fa_subject(request)
    if not subj:
        return JSONResponse({"ok": False, "message": "Session expired. Enter your email and system password again."}, status_code=401)
    st, sid, _label = subj
    try:
        codes = _gov.confirm_two_factor_setup(st, sid, payload.code)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "backup_codes": codes, "message": "Two-factor authentication is on.", **_gov.two_factor_status(st, sid)}


@app.post("/api/auth/2fa/security-disable")
def api_auth_2fa_security_disable(request: Request, payload: TwoFactorCodePayload):
    from services import governance as _gov

    subj = _security_2fa_subject(request)
    if not subj:
        return JSONResponse({"ok": False, "message": "Session expired. Enter your email and system password again."}, status_code=401)
    st, sid, _label = subj
    if _gov.two_factor_enabled(st, sid) and not _gov.verify_two_factor(st, sid, payload.code):
        return JSONResponse({"ok": False, "message": "Enter a valid authenticator or backup code to turn 2FA off."}, status_code=400)
    _gov.disable_two_factor(st, sid)
    return {"ok": True, "message": "Two-factor authentication is off.", **_gov.two_factor_status(st, sid)}


@app.post("/api/auth/2fa/security-clear")
def api_auth_2fa_security_clear(request: Request):
    request.session.pop("security_2fa_access", None)
    return {"ok": True}


@app.get("/forgot-password")
def forgot_password_page() -> Response:
    return _spa_response()


def _send_reset_email(to_email: str, reset_url: str) -> bool:
    import smtplib
    from email.message import EmailMessage

    host = os.getenv("SMTP_HOST", "").strip()
    if not host:
        return False
    port = int(os.getenv("SMTP_PORT", "587").strip() or "587")
    user = os.getenv("SMTP_USER", "").strip()
    password = (os.getenv("SMTP_PASSWORD", "") or os.getenv("SMTP_PASS", "")).strip()
    sender = os.getenv("SMTP_FROM", "").strip() or user or "noreply@postroom.local"
    msg = EmailMessage()
    msg["Subject"] = "Reset your Taslim password"
    msg["From"] = sender
    msg["To"] = to_email
    msg.set_content(f"Use this link within 30 minutes to reset your Taslim password:\n\n{reset_url}\n")
    with smtplib.SMTP(host, port, timeout=15) as server:
        server.starttls()
        if user and password:
            server.login(user, password)
        server.send_message(msg)
    return True


def _hash_reset_token(raw_token: str) -> str:
    import hashlib

    return hashlib.sha256(raw_token.strip().encode("utf-8")).hexdigest()


def _lookup_reset_token(raw_token: str) -> tuple[str, dict | None]:
    tok = raw_token.strip()
    if not tok:
        return "none", None
    tok_hash = _hash_reset_token(tok)
    row = db.get_password_reset_token(tok_hash) or db.get_password_reset_token(tok)
    if row is not None:
        return "company", row
    bg = db.get_bg_job(tok_hash, company_id=0)
    if bg is not None:
        try:
            payload = json.loads(bg.get("payload_json") or "{}")
            is_used = bool(payload.get("used", False)) or str(bg.get("status") or "").lower() == "used"
            return "user", {"id": bg["id"], "user_id": payload.get("user_id"), "expires_at": payload.get("expires_at"), "used": is_used}
        except Exception:
            return "none", None
    return "none", None


def _do_forgot_password(request: Request, email: str) -> tuple[str, str | None]:
    from datetime import datetime, timedelta, timezone

    email_clean = email.strip().lower()
    record = db.get_company_by_email(email_clean)
    user_rec = db.get_user_by_email(email_clean) if record is None else None
    exposed_reset_url: str | None = None
    if record is not None or user_rec is not None:
        token = secrets.token_urlsafe(32)
        tok_hash = _hash_reset_token(token)
        expires_at = (datetime.now(timezone.utc) + timedelta(minutes=30)).isoformat(timespec="seconds")
        if record is not None:
            db.create_password_reset_token(tok_hash, record["id"], expires_at)
        else:
            db.create_or_update_bg_job(
                tok_hash,
                0,
                job_type="user_reset",
                status="pending",
                payload_json=json.dumps({"user_id": int(user_rec["id"]), "expires_at": expires_at, "used": False}),
            )
        base = _request_base(request).rstrip("/") or os.getenv("PUBLIC_BASE_URL", "").strip().rstrip("/")
        reset_url = f"{base}/reset-password?token={token}"
        sent = False
        try:
            sent = _send_reset_email(email_clean, reset_url)
        except Exception as exc:  # noqa: BLE001
            logger.warning("Failed to send password reset email: %s", exc)
        if not sent:
            logger.warning("SMTP not configured; password reset link for %s: %s", email_clean, reset_url)
            if (user_rec and str(user_rec.get("role") or "") in ("super_admin", "company_admin")) or (record and int(record.get("is_admin") or 0) == 1) or not _is_production():
                exposed_reset_url = reset_url
    return (
        "If that email is registered, a password reset link has been generated (check your email, or server logs if SMTP is not configured).",
        exposed_reset_url,
    )


@app.post("/forgot-password")
def forgot_password(request: Request, email: str = Form()):
    msg, reset_url = _do_forgot_password(request, email)
    _flash(request, f"{msg} {reset_url}" if reset_url else msg, "ok")
    return RedirectResponse("/forgot-password", status_code=303)


@app.post("/api/auth/forgot-password")
def api_forgot_password(request: Request, payload: ForgotPasswordPayload):
    from services.rbac import check_rate_limit, client_ip

    ip = client_ip(request)
    email_norm = (payload.email or "").strip().lower()
    if not check_rate_limit(f"reset:{ip}:{email_norm}", limit=5, window_seconds=60):
        return JSONResponse({"ok": False, "message": "Too many reset requests. Please wait a minute."}, status_code=429)
    msg, reset_url = _do_forgot_password(request, payload.email)
    resp_body: dict[str, Any] = {"ok": True, "message": msg}
    if reset_url:
        resp_body["reset_url"] = reset_url
    return resp_body


def _is_reset_token_valid(row: dict | None) -> bool:
    from datetime import datetime, timezone

    if not row or row.get("used"):
        return False
    try:
        exp = datetime.fromisoformat(row["expires_at"])
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
        return exp > datetime.now(timezone.utc)
    except Exception:  # noqa: BLE001
        return False


@app.get("/reset-password")
def reset_password_page() -> Response:
    return _spa_response()


@app.get("/api/auth/reset-password/validate")
def api_validate_reset_token(token: str = ""):
    _kind, row = _lookup_reset_token(token)
    valid = _is_reset_token_valid(row)
    return {
        "ok": True,
        "valid": valid,
        "message": "" if valid else "This reset link is invalid or has expired.",
    }


def _do_reset_password(token: str, password: str, confirm_password: str) -> tuple[bool, int, str, str]:
    tok = token.strip()
    kind, row = _lookup_reset_token(tok)
    if not _is_reset_token_valid(row):
        return False, 400, "This reset link is invalid or has expired.", "/forgot-password"
    if len(password) < 8:
        return False, 400, "Use a password of at least 8 characters.", f"/reset-password?token={tok}"
    if len(password.encode()) > 72:
        return False, 400, "Password must be 72 bytes or fewer.", f"/reset-password?token={tok}"
    if password != confirm_password:
        return False, 400, "Passwords do not match.", f"/reset-password?token={tok}"
    hashed = _hash_password(password)
    if kind == "user" and row is not None:
        db.update_user_password(int(row["user_id"]), hashed, clear_must_change=True)
        db.create_or_update_bg_job(
            str(row["id"]),
            0,
            status="used",
            payload_json=json.dumps({"user_id": row["user_id"], "expires_at": row["expires_at"], "used": True}),
        )
    elif row is not None:
        db.update_company_password(int(row["company_id"]), hashed)
        db.mark_password_reset_used(str(row["token"]))
        from services.rbac import invalidate_company_sessions

        invalidate_company_sessions(int(row["company_id"]))
    _LOGIN_FAILS.clear()
    return True, 200, "Password updated. You can now log in.", "/login"


@app.post("/reset-password")
def reset_password(
    request: Request,
    token: str = Form(),
    password: str = Form(),
    confirm_password: str = Form(),
):
    ok, _status, msg, dest = _do_reset_password(token, password, confirm_password)
    _flash(request, msg, "ok" if ok else "error")
    return RedirectResponse(dest, status_code=303)


@app.post("/api/auth/reset-password")
def api_reset_password(payload: ResetPasswordPayload):
    ok, status_code, msg, _dest = _do_reset_password(payload.token, payload.password, payload.confirm_password)
    if not ok:
        return JSONResponse({"ok": False, "message": msg}, status_code=status_code)
    return {"ok": True, "message": msg}


def _do_change_password(company: dict, current_password: str, new_password: str, confirm_password: str) -> tuple[bool, str]:
    full = db.get_company_by_email(company["email"])
    if full is None or not _check_password(current_password, full["password_hash"]):
        return False, "Current password is incorrect."
    if len(new_password) < 8:
        return False, "New password must be at least 8 characters."
    if len(new_password.encode()) > 72:
        return False, "New password must be 72 bytes or fewer."
    if new_password != confirm_password:
        return False, "New passwords do not match."
    db.update_company_password(company["id"], _hash_password(new_password))
    from services.rbac import invalidate_company_sessions

    invalidate_company_sessions(int(company["id"]))
    return True, "Password changed successfully."


@app.post("/profile/password")
def profile_change_password(
    request: Request,
    current_password: str = Form(),
    new_password: str = Form(),
    confirm_password: str = Form(),
):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    ok, msg = _do_change_password(company, current_password, new_password, confirm_password)
    _flash(request, msg, "ok" if ok else "error")
    return RedirectResponse("/profile", status_code=303)


@app.post("/api/auth/force-change-password")
def api_force_change_password(request: Request, payload: ChangePasswordPayload):
    uid = request.session.get("user_id") if hasattr(request, "session") else None
    if not uid:
        return JSONResponse({"ok": False, "message": "Authentication required."}, status_code=401)
    user_row = db.get_user_by_id(int(uid))
    if not user_row:
        return JSONResponse({"ok": False, "message": "User not found."}, status_code=404)
    if not _check_password(payload.current_password, user_row["password_hash"]):
        return JSONResponse({"ok": False, "message": "Current temporary password is incorrect."}, status_code=400)
    if len(payload.new_password) < 8:
        return JSONResponse({"ok": False, "message": "New password must be at least 8 characters."}, status_code=400)
    if len(payload.new_password.encode()) > 72:
        return JSONResponse({"ok": False, "message": "New password must be 72 bytes or fewer."}, status_code=400)
    if payload.new_password != payload.confirm_password:
        return JSONResponse({"ok": False, "message": "New passwords do not match."}, status_code=400)
    db.update_user_password(int(uid), _hash_password(payload.new_password), clear_must_change=True)
    request.session.pop("must_change_password", None)
    db.record_audit_log(
        actor_id=int(uid),
        actor_email=str(user_row.get("email") or ""),
        action="force_change_password",
        target_type="user",
        target_id=str(uid),
        company_id=user_row.get("company_id"),
        ip_address=request.client.host if request.client else "",
        user_agent=request.headers.get("user-agent", ""),
    )
    role = str(user_row.get("role") or "member").lower()
    return {
        "ok": True,
        "message": "Password updated.",
        "must_change_password": False,
        "redirect_to": "/admin" if role == "super_admin" or (
            role == "company_admin" and _is_platform_company_id(user_row.get("company_id"))) else "/dashboard",
    }


@app.post("/api/profile/password")
def api_profile_change_password(request: Request, payload: ChangePasswordPayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    ok, msg = _do_change_password(company, payload.current_password, payload.new_password, payload.confirm_password)
    if not ok:
        return JSONResponse({"ok": False, "message": msg}, status_code=400)
    return {"ok": True, "message": msg}


@app.get("/register")
def register_page() -> Response:
    return _spa_response()


def _save_company_logo_bytes(company_id: int, raw_bytes: bytes) -> None:
    """Validate PNG/JPEG/WEBP magic bytes (<= 5 MB), convert to transparent PNG, and register."""
    import hashlib
    import io
    from PIL import Image
    from video_engine.logo_system import prepare_transparent_logo

    if not raw_bytes or len(raw_bytes) > 5 * 1024 * 1024:
        raise ValueError("Logo file must be under 5 MB.")
    sig = raw_bytes[:12]
    is_png = sig.startswith(b"\x89PNG\r\n\x1a\n")
    is_jpg = sig.startswith(b"\xff\xd8\xff")
    is_webp = sig[:4] == b"RIFF" and sig[8:12] == b"WEBP"
    if not (is_png or is_jpg or is_webp):
        raise ValueError("Logo must be a valid PNG, JPEG, or WEBP image.")

    dest_dir = db.DATA_DIR / "brand_assets" / f"company_{int(company_id)}"
    dest_dir.mkdir(parents=True, exist_ok=True)
    raw_path = dest_dir / "logo_upload.png"
    with Image.open(io.BytesIO(raw_bytes)) as im:
        im.convert("RGBA").save(raw_path, format="PNG")
    trans_path = dest_dir / "logo_transparent.png"
    prepare_transparent_logo(raw_path, trans_path)
    sha = hashlib.sha256(trans_path.read_bytes()).hexdigest()
    db.add_brand_asset(
        int(company_id),
        asset_type="logo",
        storage_key=str(trans_path),
        label="Uploaded Logo",
        content_type="image/png",
        sha256=sha,
        is_active=True,
    )


def _do_register(
    request: Request,
    *,
    email: str,
    password: str,
    company_name: str,
    what_they_do: str,
    audience: str,
    offer: str,
    proof: str,
    voice: str,
    brand_colors: str,
    website: str,
    username: str = "",
    contact_number: str = "",
    account_type: str = "company",
    otp_channel: str = "email",
    otp_verification_token: str = "",
    logo_bytes: bytes | None = None,
) -> tuple[bool, str, dict | None]:
    from services import otp_service

    email_clean = email.strip().lower()
    uname_clean = (username or "").strip().lower()
    acct_type = (account_type or "company").strip().lower()
    if acct_type not in ("individual", "company"):
        return False, "Account type must be 'individual' or 'company'.", None
    if not email_clean or "@" not in email_clean:
        return False, "Enter a valid email address.", None
    if uname_clean and not re.match(r"^[a-z0-9_.-]{3,40}$", uname_clean):
        return False, "Username must be 3-40 lowercase letters, numbers, '.', '_', or '-'.", None
    if contact_number and not re.match(r"^\+?[1-9]\d{6,15}$", contact_number.strip().replace(" ", "").replace("-", "")):
        return False, "Enter a valid WhatsApp / contact number (e.g. +9665XXXXXXXX).", None
    if len(password) < 8:
        return False, "Use a password of at least 8 characters.", None
    if len(password.encode("utf-8")) > 72:
        return False, "Use a password of at most 72 bytes (about 72 characters).", None

    # Default neutral profile values for Individual accounts
    if acct_type == "individual":
        company_name = company_name.strip() or (uname_clean or email_clean.split("@")[0])
        what_they_do = what_they_do.strip() or "Personal marketing & content creation"
        audience = audience.strip() or "Social media audience"
        offer = offer.strip() or "Insights, updates, and digital content"
        proof = proof.strip() or "Authentic personal voice"
        voice = voice.strip() or "Clear and engaging"
        brand_colors = brand_colors.strip() or "#0B2436"

    profile = _profile_values(
        company_name, what_they_do, audience, offer, proof, voice, brand_colors, website
    )
    if isinstance(profile, str):
        return False, profile, None
    if db.get_company_by_email(email_clean):
        return False, "That email is already registered. Log in instead.", None
    if uname_clean and db.get_company_by_username(uname_clean):
        return False, "That username is already taken.", None

    require_otp = _env_bool("REQUIRE_SIGNUP_OTP", False) or bool(otp_verification_token)
    otp_ok = False
    if require_otp:
        target = email_clean if otp_channel == "email" else contact_number.strip()
        otp_ok = otp_service.validate_verification_token(
            otp_verification_token,
            expected_target=target,
            expected_channel=otp_channel,
            purpose="signup",
        )
        if not otp_ok:
            return False, "OTP verification failed or expired. Please verify your OTP first.", None

    require_approval = _env_bool("REQUIRE_ADMIN_APPROVAL", True)
    approval_status = "pending_approval" if require_approval else "approved"
    company = db.create_company(
        email=email_clean,
        password_hash=_hash_password(password),
        username=uname_clean or None,
        contact_number=contact_number.strip(),
        account_type=acct_type,
        otp_verified=otp_ok,
        approval_status=approval_status,
        free_generation_enabled=False if require_approval else True,
        **profile,
    )
    if logo_bytes:
        try:
            _save_company_logo_bytes(int(company["id"]), logo_bytes)
        except ValueError as exc:
            return False, str(exc), None
    db.create_admin_notification(
        int(company["id"]),
        "signup_pending",
        f"New {acct_type} registration: {company['company_name']} ({email_clean}) is awaiting approval.",
    )
    request.session["company_id"] = company["id"]
    msg = (
        "Registration submitted! Your account is awaiting administrator approval."
        if require_approval
        else "Registered successfully."
    )
    return True, msg, company


@app.post("/api/auth/otp/send")
def api_otp_send(payload: OtpSendPayload):
    from services import otp_service

    try:
        res = otp_service.send_otp(target=payload.target, channel=payload.channel, purpose=payload.purpose)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    except PermissionError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=429)
    return {"ok": True, **res}


@app.post("/api/auth/otp/verify")
def api_otp_verify(payload: OtpVerifyPayload):
    from services import otp_service

    try:
        token = otp_service.verify_otp(target=payload.target, channel=payload.channel, code=payload.code, purpose=payload.purpose)
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    except PermissionError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=429)
    return {"ok": True, "otp_verification_token": token}


@app.post("/api/auth/register-with-logo")
async def api_register_with_logo(request: Request):
    form = await request.form()
    logo_file = form.get("logo")
    logo_bytes: bytes | None = None
    if logo_file is not None and hasattr(logo_file, "read"):
        from services import brand_kit_service

        raw = await logo_file.read(brand_kit_service.MAX_LOGO_BYTES + 1)  # bounded: never buffer a huge upload
        if len(raw or b"") > brand_kit_service.MAX_LOGO_BYTES:
            return JSONResponse({"ok": False, "message": "The logo is too large (5 MB maximum)."}, status_code=413)
        if raw:
            logo_bytes = raw
    ok, msg, company = _do_register(
        request,
        email=str(form.get("email") or ""),
        password=str(form.get("password") or ""),
        company_name=str(form.get("company_name") or ""),
        what_they_do=str(form.get("what_they_do") or ""),
        audience=str(form.get("audience") or ""),
        offer=str(form.get("offer") or ""),
        proof=str(form.get("proof") or ""),
        voice=str(form.get("voice") or "Professional"),
        brand_colors=str(form.get("brand_colors") or "#0B2436"),
        website=str(form.get("website") or ""),
        username=str(form.get("username") or ""),
        contact_number=str(form.get("contact_number") or ""),
        account_type=str(form.get("account_type") or "company"),
        otp_channel=str(form.get("otp_channel") or "email"),
        otp_verification_token=str(form.get("otp_verification_token") or ""),
        logo_bytes=logo_bytes,
    )
    if not ok or company is None:
        return JSONResponse({"ok": False, "message": msg}, status_code=400)
    _record_signup_plan(int(company["id"]), str(form.get("requested_tier") or ""), str(form.get("requested_period") or ""))
    from services.entitlements import get_subscription_summary
    sub = get_subscription_summary(int(company["id"]))
    logo_asset = db.get_active_brand_asset(int(company["id"]), "logo")
    return {
        "ok": True,
        "message": msg,
        "company": _public_company(company),
        "is_admin": bool(company.get("is_admin") or company.get("is_super_admin")),
        "is_super_admin": bool(company.get("is_super_admin")),
        "subscription": sub,
        "has_logo": bool(logo_asset),
        "logo_url": f"/api/profile/logo?v={logo_asset['id']}" if logo_asset else None,
        "theme_css": theme.theme_css(company),
        "theme_color": theme.theme_color(company),
    }


@app.post("/register")
def register(
    request: Request,
    email: str = Form(),
    password: str = Form(),
    company_name: str = Form(),
    what_they_do: str = Form(),
    audience: str = Form(),
    offer: str = Form(),
    proof: str = Form(),
    voice: str = Form(),
    brand_colors: str = Form(),
    website: str = Form(""),
):
    ok, msg, _company = _do_register(
        request,
        email=email,
        password=password,
        company_name=company_name,
        what_they_do=what_they_do,
        audience=audience,
        offer=offer,
        proof=proof,
        voice=voice,
        brand_colors=brand_colors,
        website=website,
    )
    return _page_result(request, msg, ok=ok, error_to="/register", success_to="/dashboard")


def _record_signup_plan(company_id: int, tier: str, period: str) -> None:
    """The plan the client picked on the sign-up form becomes a plan request for the admin to approve."""
    if not (tier or "").strip():
        return
    try:
        from services import governance as _gov

        _gov.create_plan_request(company_id, tier, period or "demo", "Chosen at sign-up")
    except Exception as exc:  # noqa: BLE001 - never fail a registration over the plan choice
        logger.warning("Could not record the sign-up plan for company %s: %s", company_id, exc)


@app.post("/api/auth/register")
def api_register(request: Request, payload: RegisterPayload):
    ok, msg, company = _do_register(
        request,
        email=payload.email,
        password=payload.password,
        company_name=payload.company_name,
        what_they_do=payload.what_they_do,
        audience=payload.audience,
        offer=payload.offer,
        proof=payload.proof,
        voice=payload.voice,
        brand_colors=payload.brand_colors,
        website=payload.website,
        username=payload.username,
        contact_number=payload.contact_number,
        account_type=payload.account_type,
        otp_channel=payload.otp_channel,
        otp_verification_token=payload.otp_verification_token,
    )
    if not ok or company is None:
        return JSONResponse({"ok": False, "message": msg}, status_code=400)
    _record_signup_plan(int(company["id"]), payload.requested_tier, payload.requested_period)
    from services.entitlements import get_subscription_summary
    sub = get_subscription_summary(int(company["id"]))
    logo_asset = db.get_active_brand_asset(int(company["id"]), "logo")
    return {
        "ok": True,
        "message": msg,
        "company": _public_company(company),
        "is_admin": bool(company.get("is_admin") or company.get("is_super_admin")),
        "is_super_admin": bool(company.get("is_super_admin")),
        "subscription": sub,
        "has_logo": bool(logo_asset),
        "logo_url": f"/api/profile/logo?v={logo_asset['id']}" if logo_asset else None,
        "theme_css": theme.theme_css(company),
        "theme_color": theme.theme_color(company),
    }


@app.post("/logout")
def logout(request: Request):
    request.session.clear()
    if _wants_json(request):
        return {"ok": True, "message": "Logged out."}
    return RedirectResponse("/login", status_code=303)


@app.post("/api/auth/logout")
def api_logout(request: Request):
    request.session.clear()
    return {"ok": True, "message": "Logged out."}


@app.get("/studio")
def studio(request: Request):
    """Legacy URL: the LinkedIn studio now lives inside the unified /create workspace."""
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    return RedirectResponse(CREATE_LINKEDIN_URL, status_code=303)


def _write_post_text(company: dict, *, platform: str, language: str, brief: str, avoid: str,
                     text: tuple[str, str], fallback: tuple[str, str], fixed_caption: str | None,
                     fact_brief: str = ""):
    """Caption for an image post that follows the chosen language and keeps every fact of the brief.

    1. Facts are pulled from the brief (offer, prices, numbers, dates, limits, call to action, contact).
    2. Three captions are written in the chosen language with every fact; the one that keeps most is used.
    3. It is polished, then checked: wrong language or a lost fact gets one repair pass.
    4. Whatever is still missing is reported to the user instead of being hidden.
    Returns (caption, plan, edited, facts, missing, notes)."""
    from services import post_facts

    # A saved offer named in the brief: its price, dates and call to action join the facts to keep, unless the
    # brief gives its own (the brief wins, and a different price is pointed out to the user).
    offer_facts: list[str] = []
    offer_notes: list[str] = []
    try:
        offers, _approved = db.company_offers(db.get_company(int(company["id"])) or company)
    except Exception:  # noqa: BLE001
        offers = []
    src_text = (fact_brief or brief).lower()
    brief_prices = post_facts.price_numbers(fact_brief or brief)
    for o in offers:
        name = str(o.get("name") or "").strip()
        if not name or name.lower() not in src_text:
            continue
        price = str(o.get("price") or "").strip()
        offer_price_nums = post_facts._numbers(price)
        if price and brief_prices and offer_price_nums and not offer_price_nums & brief_prices:
            offer_notes.append(f"The brief's price differs from the saved offer \"{name}\" ({price}). "
                               "You chose the brief's price.")
        elif price and not brief_prices:
            offer_facts.append(f"{name}: {price}")
        for key in ("valid_until", "call_to_action"):
            if o.get(key) and str(o[key]).lower() not in src_text:
                offer_facts.append(str(o[key]))

    def run(prov: tuple[str, str]):
        p_name, p_model = prov

        def complete(system: str, user: str, temperature: float) -> dict:
            return generate._complete(p_name, p_model, system, user, temperature)

        source = (fact_brief or brief).strip()
        facts = post_facts.extract_facts(source, complete) if source else []
        facts += [f for f in offer_facts if f.lower() not in {x.lower() for x in facts}]
        plan = generate.strategize(company, p_name, p_model, avoid, brief, platform=platform, language=language,
                                   facts=facts)
        caps = plan["captions"]
        order = [plan["recommended"], *[i for i in range(len(caps)) if i != plan["recommended"]]]

        def score(i: int) -> tuple[int, int]:
            lost = post_facts.missing_facts(caps[i], facts, None)  # numbers only: quick, no extra call
            return (int(post_facts.language_ok(caps[i], language)), -len(lost))

        best = max(order, key=score) if facts or language != "en" else plan["recommended"]
        chosen = fixed_caption or caps[best]
        edited = generate.edit_caption(company, p_name, p_model, chosen, plan["art_direction"], platform=platform,
                                       language=language, facts=facts)
        caption = fixed_caption or edited["caption"]
        missing = post_facts.missing_facts(caption, facts, complete)
        if not fixed_caption and (missing or not post_facts.language_ok(caption, language)):
            logger.info("Post repair: language ok=%s, missing facts=%s", post_facts.language_ok(caption, language),
                        missing)
            fixed = generate.edit_caption(company, p_name, p_model, caption, plan["art_direction"],
                                          platform=platform, language=language, facts=facts, missing=missing)
            if post_facts.language_ok(fixed["caption"], language) or not post_facts.language_ok(caption, language):
                edited, caption = fixed, fixed["caption"]
                missing = post_facts.missing_facts(caption, facts, complete)
        return caption, plan, edited, facts, missing

    used = text
    try:
        caption, plan, edited, facts, missing = run(text)
    except generate.GenerationError:
        if text == fallback:
            raise
        logger.warning("Gemini could not write the post; writing it with %s instead", fallback[0])
        used = fallback
        caption, plan, edited, facts, missing = run(fallback)
    notes: list[str] = list(offer_notes)
    if not post_facts.language_ok(caption, language):
        notes.append(f"Check the language: the caption is not fully in {post_facts.LANGUAGE_NAMES[language]}.")
    if missing:
        notes.append("Not in the caption yet: " + "; ".join(missing) + ".")
    if brief.strip() and not plan.get("brief_matches_company", True):
        what = plan.get("brief_business") or "a different business"
        notes.append(f"This brief looks like {what}, but this workspace is {company.get('company_name')}. "
                     "Switch workspace or edit the brief if that is not intended.")
    # F-23 / D-01: claims nothing the business gave supports, and wording it blocked, are removed in one
    # rewrite; anything still there is flagged before approval.
    try:
        fresh_company = db.get_company(int(company["id"])) or company
        offers_all, approved_facts = db.company_offers(fresh_company)
        blocked = db.profile_extra(fresh_company)["blocked_wording"]
        sources = " ".join([fact_brief or brief, brief, json.dumps(offers_all, ensure_ascii=False),
                            " ".join(approved_facts)] + [str(company.get(k) or "") for k in (
                                "company_name", "what_they_do", "audience", "offer", "proof", "voice", "website")])
        claims = post_facts.unsupported_claims(caption, sources, platform=platform)
        hits = post_facts.blocked_hits(caption, blocked)
        english_left = post_facts.untranslated_words(caption, language)
        if (claims or hits or english_left) and not fixed_caption:
            p_name, p_model = used
            try:
                fixed = generate.edit_caption(company, p_name, p_model, caption, plan.get("art_direction") or "",
                                              platform=platform, language=language, facts=facts,
                                              remove=[*claims, *hits], translate=english_left)
                new_cap = fixed.get("caption") or caption
                if post_facts.language_ok(new_cap, language) and len(
                        post_facts.missing_facts(new_cap, facts, None)) <= len(missing):
                    caption, edited = new_cap, {**edited, **fixed}
                    claims = post_facts.unsupported_claims(caption, sources, platform=platform)
                    hits = post_facts.blocked_hits(caption, blocked)
            except Exception:  # noqa: BLE001
                logger.debug("Claim removal pass failed", exc_info=True)
        if hits:
            notes.append("Blocked wording is still in the caption: " + "; ".join(hits) + ". Edit it before approving.")
        if claims:
            notes.append("Check before approving, not in your brief or approved facts: " + "; ".join(claims)
                         + ". Remove it or add it to Settings › Services, offers and approved facts.")
    except Exception:  # noqa: BLE001
        logger.debug("Claim check skipped", exc_info=True)
    return caption, plan, edited, facts, missing, notes


def _do_studio_generate(
    company: dict,
    *,
    provider: str,
    model_openai: str,
    model_gemini: str,
    brief: str,
    content_language: str,
    image_format: str,
    visual_style: str,
    platform: str = "linkedin",
) -> tuple[bool, int, str, dict | None]:
    from services.entitlements import check_generation_entitlement
    from video_engine.caption_extractor import extract_explicit_caption
    from video_engine.logo_system import company_logo_path, composite_logo_on_image_bytes

    # Normalise first, then check the plan against the provider that will actually be called (an unknown name
    # used to pass the "paid" check and then fall back to OpenAI).
    provider = generate.normalize_provider(provider)
    ent = check_generation_entitlement(company, resource_type="image", is_paid_provider=(provider == "openai"))
    if not ent.allowed:
        return False, ent.status_code, ent.reason, None

    extracted = extract_explicit_caption(main_description=brief)
    visual_brief = extracted.stripped_description if extracted.is_explicit else brief
    caption_source = extracted.source
    language = content_language if content_language in ("en", "ar", "both") else "en"

    platform_rule = _IMAGE_POST_PLATFORM_RULES.get((platform or "").strip().lower())
    if platform_rule:
        visual_brief = f"{visual_brief.strip()} ({platform_rule})".strip()
    provider = generate.normalize_provider(provider)
    selected_model = {"openai": model_openai, "gemini": model_gemini}[provider]
    model = generate.resolve_model(provider, selected_model)
    previous = db.latest_draft(company["id"])
    avoid = previous["angle"] if previous else ""
    previous_style = previous.get("visual_style") if previous else None
    # Writing (captions, image brief) goes to free Gemini when its key is set, so OpenAI credit is spent only on
    # the picture itself; TEXT_PROVIDER=openai keeps the writing on OpenAI. Any Gemini failure falls back to OpenAI.
    text_provider, text_model = provider, model
    if os.getenv("TEXT_PROVIDER", "gemini").strip().lower() == "gemini" and os.getenv("GEMINI_API_KEY", "").strip():
        text_provider, text_model = "gemini", generate.resolve_model("gemini", model_gemini)
    try:
        caption_text, plan, edited, facts, missing, notes = _write_post_text(
            company, platform=platform or "linkedin", language=language, brief=visual_brief, avoid=avoid,
            text=(text_provider, text_model), fallback=(provider, model),
            fixed_caption=extracted.text if extracted.is_explicit else None,
            fact_brief=extracted.stripped_description if extracted.is_explicit else brief,
        )
        final_caption = format_post(caption_text, platform or "")
        img_plan = generate.build_image_plan(
            company,
            edited["image_brief"],
            caption=final_caption,
            brief=visual_brief,
            image_format=image_format,
            visual_style=visual_style,
            previous_style=previous_style,
        )
        draft = db.create_draft(
            company_id=company["id"],
            created_by=company.get("user_id"),
            angle=plan["angle"],
            provider=provider,
            model=model,
            captions=[final_caption] if extracted.is_explicit else plan["captions"],
            caption=final_caption,
            alt_text=edited["alt_text"],
            image_prompt=img_plan.prompt,
            image_format=img_plan.linkedin_format.key,
            visual_style=img_plan.visual_style.key,
            platform=(platform or "linkedin").strip().lower(),
            content_language=language,
            brief=brief,
            facts=[{"fact": f, "kept": f not in missing} for f in facts],
        )
        brand = resolve_brand_guidelines(company)
        from services import cost_book

        paid_ok, _why = cost_book.paid_allowed(int(company["id"]), cost_book.image_cost(f"paid:{provider}"))
        generate.FORCE_FREE_IMAGES.set(not paid_ok)
        png_bytes, report = generate.render_image_bytes(
            img_plan.prompt,
            provider=provider,
            image_format=img_plan.linkedin_format.key,
            brand=brand,
            plan=img_plan,
        )
        cost_book.record_image(int(company["id"]), int(draft["id"]), generate.LAST_IMAGE_SOURCE.get(), provider,
                               str(draft.get("model") or ""))
        # One logo only: the image step already places the brand logo on the calmest corner when one is set.
        trans_logo = None if getattr(report, "logo_applied", False) else company_logo_path(company["id"])
        if trans_logo:
            png_bytes = composite_logo_on_image_bytes(png_bytes, trans_logo, corner="top_right")
        _store_draft_image(
            draft["id"],
            company["id"],
            png_bytes,
            json.dumps({**report.to_dict(), "caption_source": caption_source, "transparent_logo_applied": bool(trans_logo)}),
        )
        fresh = db.get_draft(draft["id"], company["id"])
        if fresh is not None:
            fresh = {**fresh, "caption_source": caption_source, "notes": notes}
        message = "A new post is ready. Review the caption and image, then approve it."
        if notes:
            message += " " + " ".join(notes)
        return True, 200, message, fresh
    except generate.GenerationError as exc:
        return False, 400, str(exc), None
    except Exception as exc:  # noqa: BLE001
        logger.exception("LinkedIn post generation failed for company %s", company["id"])
        return False, 400, f"Could not generate the post: {exc}", None


@app.post("/studio/generate")
def studio_generate(
    request: Request,
    provider: str = Form(generate.DEFAULT_PROVIDER),
    model_openai: str = Form(""),
    model_gemini: str = Form(""),
    brief: str = Form(""),
    content_language: str = Form("en"),
    image_format: str = Form("square"),
    visual_style: str = Form("auto"),
):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        if _wants_json(request):
            return JSONResponse(
                {"ok": False, "message": "Register or log in before generating."},
                status_code=401,
            )
        return company
    ok, status_code, message, _draft = _do_studio_generate(
        company,
        provider=provider,
        model_openai=model_openai,
        model_gemini=model_gemini,
        brief=brief,
        content_language=content_language,
        image_format=image_format,
        visual_style=visual_style,
    )
    return _publish_result(request, message, ok=ok, status_code=status_code)


@app.post("/api/studio/generate")
def api_studio_generate(request: Request, payload: StudioGeneratePayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    # D-03: a price in the brief that differs from the saved offer stops generation until the user chooses.
    from services import post_facts

    brief = payload.brief
    try:
        offers, _facts = db.company_offers(db.get_company(int(company["id"])) or company)
    except Exception:  # noqa: BLE001
        offers = []
    conflicts = post_facts.price_conflicts(brief, offers)
    if conflicts and payload.price_choice not in ("brief", "saved"):
        c = conflicts[0]
        return JSONResponse({
            "ok": False, "code": "price_conflict", "conflicts": conflicts,
            "message": f"The brief says {c['brief_price']} but the saved offer \"{c['offer']}\" says "
                       f"{c['saved_price']}. Choose which price to use before anything is made.",
        }, status_code=409)
    if conflicts and payload.price_choice == "saved":
        brief = post_facts.use_saved_price(brief, conflicts)
    ok, status_code, message, draft = _do_studio_generate(
        company,
        provider=payload.provider,
        model_openai=payload.model_openai,
        model_gemini=payload.model_gemini,
        brief=brief,
        content_language=payload.content_language,
        image_format=payload.image_format,
        visual_style=payload.visual_style,
        platform=payload.platform,
    )
    if not ok:
        return JSONResponse({"ok": False, "message": message}, status_code=status_code)
    return {"ok": True, "message": message, "draft": draft, "has_image": _draft_has_image(draft)}


def _do_studio_approve(company: dict, draft_id: int, caption: str) -> tuple[bool, str, dict | None]:
    creator_id = _scoped_creator_id(company)
    draft = db.get_draft(draft_id, company["id"], created_by=creator_id)
    clean = caption.strip()
    if draft is None or not clean:
        return False, "Generate a post before approving it.", None
    if draft.get("linkedin_post_id"):
        return False, "This post is already on LinkedIn.", draft
    db.update_draft(draft["id"], company["id"], caption=clean[:3000], approved=1)
    return True, "Approved. Publish it now or schedule it for later.", db.get_draft(draft["id"], company["id"])


@app.post("/studio/approve")
def studio_approve(
    request: Request,
    draft_id: int = Form(),
    caption: str = Form(),
):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        if _wants_json(request):
            return JSONResponse(
                {"ok": False, "message": "Register or log in before approving."},
                status_code=401,
            )
        return company
    ok, msg, _draft = _do_studio_approve(company, draft_id, caption)
    return _publish_result(request, msg, ok=ok)


@app.post("/api/studio/approve")
def api_studio_approve(request: Request, payload: StudioApprovePayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    # D-07: a connected Page that looks like another business blocks approval until the person confirms it.
    if not payload.confirm_account:
        mismatch = _account_mismatch_for_draft(company, payload.draft_id)
        if mismatch:
            return JSONResponse({"ok": False, "code": "account_mismatch", "message": mismatch}, status_code=409)
    # F-02: every supplied fact must be in the caption, unless the person marks it as not needed.
    missing = _missing_facts_for_approval(company, payload.draft_id, payload.caption, payload.not_needed)
    if missing:
        return JSONResponse({
            "ok": False, "code": "missing_facts", "missing": missing,
            "message": "These facts from the brief are not in the caption: " + "; ".join(missing)
                       + ". Add them, or mark them as not needed for this version.",
        }, status_code=409)
    ok, msg, draft = _do_studio_approve(company, payload.draft_id, payload.caption)
    if not ok:
        return JSONResponse({"ok": False, "message": msg}, status_code=400)
    return {"ok": True, "message": msg, "draft": draft, "has_image": _draft_has_image(draft)}


def _missing_facts_for_approval(company: dict, draft_id: int, caption: str, not_needed: list[str]) -> list[str]:
    """Facts of this draft that the caption about to be approved does not contain (and records the result)."""
    from services import post_facts

    draft = db.get_draft(draft_id, int(company["id"]))
    if not draft:
        return []
    entries = [f if isinstance(f, dict) else {"fact": str(f), "kept": True} for f in (draft.get("facts") or [])]
    skip = {x.strip().lower() for x in not_needed or []}
    for e in entries:
        if str(e.get("fact") or "").strip().lower() in skip:
            e["not_needed"] = True
    check = [str(e["fact"]) for e in entries if e.get("fact") and not e.get("not_needed")]
    if not check:
        return []
    provider, model = str(draft.get("provider") or "gemini"), str(draft.get("model") or "")

    def complete(system: str, user: str, temperature: float) -> dict:
        return generate._complete(provider, model, system, user, temperature)

    try:
        missing = post_facts.missing_facts(caption, check, complete)
    except Exception:  # noqa: BLE001 - numbers-only check when the model is unavailable
        missing = post_facts.missing_facts(caption, check, None)
    lost = {m.lower() for m in missing}
    for e in entries:
        if e.get("fact") and not e.get("not_needed"):
            e["kept"] = str(e["fact"]).lower() not in lost
    try:
        with db.session() as conn:
            conn.execute("UPDATE drafts SET facts_json = ? WHERE id = ? AND company_id = ?",
                         (json.dumps(entries, ensure_ascii=False), int(draft_id), int(company["id"])))
    except Exception:  # noqa: BLE001
        logger.debug("facts_json not updated", exc_info=True)
    return missing


class RequestChangesPayload(BaseModel):
    draft_id: int
    comment: str = ""


@app.post("/api/studio/request-changes")
def api_studio_request_changes(request: Request, payload: RequestChangesPayload):
    """D-07: the approver asks for changes instead of approving. The comment is kept in the post's history and
    the team is told; approval is removed until a new version is approved."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    comment = " ".join((payload.comment or "").split())[:500]
    if not comment:
        return JSONResponse({"ok": False, "message": "Write what should change."}, status_code=400)
    draft = db.get_draft(payload.draft_id, int(company["id"]))
    if draft is None:
        return JSONResponse({"ok": False, "message": "Post not found."}, status_code=404)
    db.update_draft(draft["id"], int(company["id"]), approved=0)
    from datetime import datetime, timezone

    try:
        with db.session() as conn:
            conn.execute(
                "INSERT INTO draft_versions (company_id, draft_id, version, caption, image_key, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (int(company["id"]), int(draft["id"]), int(draft.get("version") or 1), draft.get("caption"),
                 draft.get("image_key"), f"changes requested: {comment}"[:200],
                 datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")))
        from services import governance as gov

        gov.notify_client(int(company["id"]), "changes_requested", "Changes requested on a post",
                          comment, link=f"/create?platform={draft.get('platform') or 'linkedin'}&format=image"
                                        f"&draft_id={draft['id']}", ref_type="draft", ref_id=int(draft["id"]))
    except Exception:  # noqa: BLE001
        logger.debug("Change request not fully recorded", exc_info=True)
    return {"ok": True, "message": "Changes requested. The post stays unapproved until a new version is approved.",
            "draft": db.get_draft(draft["id"], int(company["id"]))}


def _account_mismatch_for_draft(company: dict, draft_id: int) -> str:
    """Message when this post's channel is connected to a Page whose name does not match the business."""
    draft = db.get_draft(draft_id, int(company["id"]))
    key = {"facebook_page": "facebook_page", "instagram_reels": "instagram_reels",
           "linkedin_organization": "linkedin_organization"}.get(str((draft or {}).get("platform") or ""))
    if not key:
        return ""
    try:
        from services import channel_readiness

        ch = next((c for c in channel_readiness.for_company(int(company["id"])) if c["platform"] == key), None)
    except Exception:  # noqa: BLE001
        return ""
    if ch and ch.get("connected") and ch.get("account_matches") is False:
        return (f"The connected {ch['label']} is \"{ch['account_name']}\", which does not look like "
                f"{company.get('company_name')}. Connect the right account, or confirm this is correct.")
    return ""


@app.get("/api/drafts/{draft_id}/siblings")
def api_draft_siblings(request: Request, draft_id: int):
    """D-04: the other channel versions written from the same brief, to compare side by side."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    draft = db.get_draft(draft_id, int(company["id"]))
    if draft is None:
        return JSONResponse({"ok": False, "message": "Post not found."}, status_code=404)
    brief = " ".join(str(draft.get("brief") or "").split())
    if not brief:
        return {"ok": True, "versions": []}
    out = []
    for d in db.list_drafts(int(company["id"]), limit=60):
        if " ".join(str(d.get("brief") or "").split()) != brief:
            continue
        out.append({"id": d["id"], "platform": d.get("platform") or "linkedin", "caption": d.get("caption") or "",
                    "language": d.get("content_language") or "", "approved": bool(d.get("approval_valid")),
                    "facts": d.get("facts") or [], "has_image": _draft_has_image(d),
                    "published": d.get("published") or {}, "is_current": int(d["id"]) == int(draft_id)})
    return {"ok": True, "versions": out[:8]}


def _do_studio_revise(company: dict, draft_id: int) -> tuple[bool, str, dict | None]:
    creator_id = _scoped_creator_id(company)
    draft = db.get_draft(draft_id, company["id"], created_by=creator_id)
    if draft is None:
        return False, "Generate a post before editing it.", None
    if draft.get("linkedin_post_id"):
        return False, "This post is already on LinkedIn.", draft
    db.update_draft(draft["id"], company["id"], approved=0)
    return True, "Edit the caption, then approve it again.", db.get_draft(draft["id"], company["id"])


@app.post("/studio/revise")
def studio_revise(request: Request, draft_id: int = Form()):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    ok, msg, _draft = _do_studio_revise(company, draft_id)
    _flash(request, msg, "ok" if ok else "error")
    return RedirectResponse(_back_to(request), status_code=303)


@app.post("/api/studio/rewrite")
def api_studio_rewrite(request: Request, payload: StudioDraftIdPayload):
    """D-04: write this channel's caption again from the same brief (same facts, same language, same picture).
    The result is a new version that needs approval."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    draft = db.get_draft(payload.draft_id, int(company["id"]), created_by=_scoped_creator_id(company))
    if draft is None:
        return JSONResponse({"ok": False, "message": "Post not found."}, status_code=404)
    if draft.get("published"):
        return JSONResponse({"ok": False, "message": "This post is already live."}, status_code=409)
    brief = str(draft.get("brief") or "").strip()
    platform = str(draft.get("platform") or "linkedin")
    language = str(draft.get("content_language") or "en")
    provider = generate.normalize_provider(str(draft.get("provider") or generate.DEFAULT_PROVIDER))
    model = generate.resolve_model(provider, str(draft.get("model") or ""))
    text_provider, text_model = provider, model
    if os.getenv("TEXT_PROVIDER", "gemini").strip().lower() == "gemini" and os.getenv("GEMINI_API_KEY", "").strip():
        text_provider, text_model = "gemini", generate.resolve_model("gemini", "")
    try:
        caption, _plan, _edited, facts, missing, notes = _write_post_text(
            company, platform=platform, language=language, brief=brief, avoid=str(draft.get("angle") or ""),
            text=(text_provider, text_model), fallback=(provider, model), fixed_caption=None, fact_brief=brief)
    except generate.GenerationError as exc:
        return JSONResponse({"ok": False, "message": f"Could not write it again: {exc}"}, status_code=502)
    db.update_draft(draft["id"], int(company["id"]), caption=format_post(caption, platform)[:3000])
    try:
        with db.session() as conn:
            conn.execute("UPDATE drafts SET facts_json = ? WHERE id = ? AND company_id = ?",
                         (json.dumps([{"fact": f, "kept": f not in missing} for f in facts], ensure_ascii=False),
                          int(draft["id"]), int(company["id"])))
    except Exception:  # noqa: BLE001
        logger.debug("facts_json not updated", exc_info=True)
    fresh = db.get_draft(draft["id"], int(company["id"]))
    msg = "Written again. Review and approve this new version." + (f" {' '.join(notes)}" if notes else "")
    return {"ok": True, "message": msg, "draft": fresh, "has_image": _draft_has_image(fresh)}


@app.post("/api/studio/revise")
def api_studio_revise(request: Request, payload: StudioDraftIdPayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    ok, msg, draft = _do_studio_revise(company, payload.draft_id)
    if not ok:
        return JSONResponse({"ok": False, "message": msg}, status_code=400)
    return {"ok": True, "message": msg, "draft": draft, "has_image": _draft_has_image(draft)}


async def _do_studio_publish(company: dict, draft_id: int) -> tuple[bool, int, str, str]:
    draft = await run_in_threadpool(db.get_draft, draft_id, company["id"])
    caption = (draft.get("caption") or "").strip() if draft else ""
    if draft is None or not caption:
        return False, 400, "Generate a post before publishing.", ""
    if not db.draft_approval_valid(draft):
        if draft.get("approved"):
            return False, 409, "This version changed after it was approved. Approve it again before posting.", ""
        return False, 400, "Approve the caption before posting.", ""
    if draft.get("image_status") == db.PUBLISH_UNCONFIRMED:
        await run_in_threadpool(db.acknowledge_unconfirmed_publish, draft["id"], company["id"])
        return (
            False,
            409,
            "The last attempt did not get a confirmation from LinkedIn, so it may already be live. "
            "Check your LinkedIn profile first. If the post is not there, click Post again.",
            "",
        )
    connection = await run_in_threadpool(db.get_linkedin, company["id"])
    if not connection or not connection.get("access_token") or not connection.get("member_sub"):
        return False, 400, "Connect LinkedIn (or reconnect it) before posting.", ""
    from video.social.base import SocialAuthError
    from video.social.oauth import fresh_linkedin_token

    try:
        access_token = await run_in_threadpool(fresh_linkedin_token, company["id"], connection)
    except SocialAuthError as exc:
        return False, 401, str(exc), ""
    if not await run_in_threadpool(db.claim_draft_for_publish, draft["id"], company["id"]):
        return (
            False,
            409,
            "This post is already published, being published, or its image expired. Refresh the page.",
            "",
        )

    def _release(status: str) -> None:
        db.update_draft(
            draft["id"],
            company["id"],
            image_status=status,
            image_expires_at=temp_storage.compute_expiry_iso(),
        )

    image_bytes = await run_in_threadpool(_load_draft_image_bytes, draft)
    if not image_bytes:
        await run_in_threadpool(_release, temp_storage.STATUS_UPLOADED)
        return False, 400, "This draft image is missing or expired. Regenerate the image first.", ""
    try:
        post_id = await linkedin.publish_image_post(
            access_token=access_token,
            member_sub=connection["member_sub"],
            caption=format_post(caption)[:3000],
            image_bytes=image_bytes,
            alt_text=draft.get("alt_text") or "",
        )
    except linkedin.LinkedInUnconfirmedError as exc:
        logger.warning("LinkedIn publish unconfirmed for draft %s: %s", draft["id"], exc)
        await run_in_threadpool(_release, db.PUBLISH_UNCONFIRMED)
        return (
            False,
            504,
            "LinkedIn did not confirm the post in time. It may already be live: check your profile before "
            "posting again.",
            "",
        )
    except linkedin.LinkedInError as exc:
        await run_in_threadpool(_release, temp_storage.STATUS_UPLOADED)
        return False, 502, str(exc), ""
    except Exception as exc:  # noqa: BLE001
        logger.exception("LinkedIn publish failed for draft %s", draft["id"])
        await run_in_threadpool(_release, temp_storage.STATUS_UPLOADED)
        return False, 502, f"Could not publish post: {exc}", ""
    await run_in_threadpool(
        lambda: db.update_draft(
            draft["id"],
            company["id"],
            caption=caption[:3000],
            linkedin_post_id=post_id or "published",
            image_status=temp_storage.STATUS_PUBLISHED,
            image_expires_at=temp_storage.compute_expiry_iso(),
        )
    )
    live_url = f"https://www.linkedin.com/feed/update/{post_id}/" if post_id else ""
    await run_in_threadpool(db.record_draft_published, draft["id"], company["id"], "linkedin_personal",
                            url=live_url, post_id=post_id)
    # Recorded like every other channel, so counts and the library agree (F-24).
    await run_in_threadpool(lambda: social_service._record_publication_safe(
        int(company["id"]), platform="linkedin_personal", status="published", draft_id=int(draft["id"]),
        caption=caption[:3000], external_post_id=post_id, external_url=live_url))
    from video_engine.brand_learning import forget as _forget_style

    _forget_style(company["id"])  # the next post or video learns from this approved one
    try:
        from video.social.service import _record_publication_safe

        await run_in_threadpool(
            lambda: _record_publication_safe(
                int(company["id"]),
                platform="linkedin",
                status="published",
                draft_id=int(draft["id"]),
                caption=caption[:3000],
                external_post_id=post_id or "published",
            )
        )
    except Exception:
        logger.debug("Could not record LinkedIn publication row for draft %s", draft["id"], exc_info=True)
    return True, 200, "Posted to your LinkedIn profile.", post_id or ""


@app.post("/studio/publish")
async def studio_publish(
    request: Request,
    draft_id: int = Form(),
):
    company = await run_in_threadpool(_require_company, request)
    if isinstance(company, RedirectResponse):
        if _wants_json(request):
            return JSONResponse(
                {"ok": False, "message": "Log in before posting.", "login_url": "/login"},
                status_code=401,
            )
        return company
    ok, status_code, message, post_id = await _do_studio_publish(company, draft_id)
    return _publish_result(request, message, ok=ok, status_code=status_code, post_id=post_id)


class MetaPublishPayload(BaseModel):
    platform: str = "facebook_page"
    draft_id: int | None = None
    caption: str = ""


@app.get("/api/media/public/{token}")
def api_media_public(token: str, request: Request, exp: int = 0, sig: str = ""):
    """Unauthenticated, signed + expiring media download (supports draft_id or storage media_key + Range 206)."""
    if token.isdigit() and exp > 0:
        draft_id = int(token)
        draft = db.get_draft_by_id(draft_id) if hasattr(db, "get_draft_by_id") else None
        if draft is None:
            with db.session() as conn:
                row = conn.execute("SELECT * FROM drafts WHERE id = ?", (draft_id,)).fetchone()
                draft = dict(row) if row else None
        if draft is None or not social_service.verify_public_image_signature(draft_id, int(draft["company_id"]), exp, sig):
            return JSONResponse({"ok": False, "message": "Not found."}, status_code=404)
        image_bytes = _load_draft_image_bytes(draft)
        if not image_bytes:
            return JSONResponse({"ok": False, "message": "Not found."}, status_code=404)
        return Response(
            content=image_bytes,
            media_type="image/jpeg",
            headers={
                "Cache-Control": "private, max-age=600",
                "Accept-Ranges": "bytes",
                "Content-Length": str(len(image_bytes)),
                "ngrok-skip-browser-warning": "true",
            },
        )

    media_key = social_service.verify_media_token(token, sig)
    if not media_key:
        return JSONResponse({"ok": False, "message": "Invalid or expired media link."}, status_code=404)

    import mimetypes
    from storage import get_storage

    backend = get_storage()
    if not backend.exists(media_key):
        return JSONResponse({"ok": False, "message": "Media not found."}, status_code=404)
    data = backend.read_bytes(media_key)
    total = len(data)
    ctype = mimetypes.guess_type(media_key)[0] or "application/octet-stream"
    common_headers = {
        "Cache-Control": "private, max-age=600",
        "Accept-Ranges": "bytes",
        "ngrok-skip-browser-warning": "true",
    }
    range_hdr = (request.headers.get("range") or "").strip()
    if range_hdr.startswith("bytes=") and total > 0:
        spec = range_hdr[6:].split(",")[0].strip()
        start_s, _, end_s = spec.partition("-")
        try:
            start = int(start_s) if start_s else 0
            end = int(end_s) if end_s else total - 1
            start = max(0, min(start, total - 1))
            end = max(start, min(end, total - 1))
        except ValueError:
            return Response(status_code=416, headers={"Content-Range": f"bytes */{total}"})
        chunk = data[start : end + 1]
        return Response(
            content=chunk,
            status_code=206,
            media_type=ctype,
            headers={
                **common_headers,
                "Content-Range": f"bytes {start}-{end}/{total}",
                "Content-Length": str(len(chunk)),
            },
        )
    return Response(
        content=data,
        media_type=ctype,
        headers={
            **common_headers,
            "Content-Length": str(total),
        },
    )


@app.get("/api/media/source")
def api_media_source(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {"ok": True, **social_service.active_media_url_source()}


@app.post("/api/media/test-public-link")
def api_test_public_link(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    src = social_service.active_media_url_source()
    if src["source"] == "none" or not src["base_url"]:
        return JSONResponse(
            {"ok": False, "source": "none", "message": "No public media URL source configured (S3_PUBLIC_BASE_URL, PUBLIC_MEDIA_BASE_URL, or NGROK_AUTODETECT=1)."},
            status_code=400,
        )
    from storage import build_media_key, get_storage
    from video.social.publishers import InstagramReelsPublisher

    key = build_media_key(int(company["id"]), "preflight", "txt")
    st = get_storage()
    st.put(key, b"postroom-preflight-ok", "text/plain")
    try:
        url = social_service.get_public_media_url(key, ttl_seconds=600)
        check = InstagramReelsPublisher.preflight_check_media_url(url)
        return {"ok": True, **src, "test_url": url, "preflight": check}
    except Exception as exc:
        return JSONResponse(
            {"ok": False, **src, "message": str(exc)},
            status_code=502,
        )


class SocialMultiPublishPayload(BaseModel):
    platforms: list[str]
    draft_id: int | None = None
    caption: str = ""


@app.post("/api/social/publish")
def api_social_publish(request: Request, payload: SocialMultiPublishPayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    if payload.draft_id is None:
        return JSONResponse({"ok": False, "message": "Publish from an approved post."}, status_code=400)
    from services.publish_service import PublishBlocked, publish_draft

    try:
        return publish_draft(company, payload.draft_id, payload.platforms, caption=payload.caption)
    except PublishBlocked as exc:
        return JSONResponse({"ok": False, "code": exc.code, "message": str(exc)}, status_code=exc.status)


@app.post("/api/meta/publish")
def api_meta_publish(request: Request, payload: MetaPublishPayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    if payload.draft_id is None:
        return JSONResponse({"ok": False, "message": "Publish from an approved post."}, status_code=400)
    from services.publish_service import PublishBlocked, publish_draft

    try:
        res = publish_draft(company, payload.draft_id, [payload.platform], caption=payload.caption)
    except PublishBlocked as exc:
        return JSONResponse({"ok": False, "code": exc.code, "message": str(exc)}, status_code=exc.status)
    first = (res.get("results") or [{}])[0]
    if first.get("needs_reconnect"):
        return JSONResponse({"ok": False, "message": first.get("message"), "needs_reconnect": True}, status_code=401)
    if not first.get("ok"):
        return JSONResponse({"ok": False, "message": first.get("message") or "Could not publish."}, status_code=502)
    return first


class SchedulePayload(BaseModel):
    kind: str = "image"  # image | video
    draft_id: int | None = None
    job_id: int | None = None
    platforms: list[str] = []
    caption: str = ""
    when: str = ""  # local date and time in Riyadh time, e.g. 2027-01-05T09:30


class ReschedulePayload(BaseModel):
    when: str = ""


def _schedule_error(exc: Exception) -> JSONResponse:
    return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)


@app.get("/api/schedule")
def api_schedule_list(request: Request, start: str = "", end: str = ""):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import scheduler

    try:
        items = scheduler.list_for(int(company["id"]), start=start or None, end=end or None)
    except scheduler.ScheduleError as exc:
        return _schedule_error(exc)
    return {"ok": True, "items": items, "timezone": "Riyadh time"}


@app.post("/api/schedule")
def api_schedule_create(request: Request, payload: SchedulePayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    if request.session.get("impersonator_id"):
        return JSONResponse({"ok": False, "message": "Only the client can schedule their own posts. Send it to "
                             "them for approval instead."}, status_code=403)
    from services import scheduler

    try:
        item = scheduler.create(int(company["id"]), kind=payload.kind, platforms=payload.platforms,
                                when=payload.when, draft_id=payload.draft_id, job_id=payload.job_id,
                                caption=payload.caption, created_by=company.get("user_id"))
    except scheduler.ScheduleError as exc:
        return _schedule_error(exc)
    return {"ok": True, "item": item, "message": f"Scheduled for {item.get('when_label')}."}


@app.post("/api/schedule/{schedule_id}/move")
def api_schedule_move(request: Request, schedule_id: int, payload: ReschedulePayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import scheduler

    try:
        item = scheduler.reschedule(int(company["id"]), schedule_id, payload.when)
    except scheduler.ScheduleError as exc:
        return _schedule_error(exc)
    return {"ok": True, "item": item, "message": f"Moved to {item.get('when_label')}."}


@app.post("/api/schedule/{schedule_id}/retry")
def api_schedule_retry(request: Request, schedule_id: int):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import scheduler

    try:
        item = scheduler.retry_now(int(company["id"]), schedule_id)
    except scheduler.ScheduleError as exc:
        return _schedule_error(exc)
    return {"ok": True, "item": item, "message": "Queued again. It goes out within a minute."}


@app.post("/api/schedule/{schedule_id}/cancel")
def api_schedule_cancel(request: Request, schedule_id: int):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import scheduler

    if not scheduler.cancel(int(company["id"]), schedule_id):
        return JSONResponse({"ok": False, "message": "Only a scheduled or failed post can be cancelled."},
                            status_code=400)
    return {"ok": True, "message": "Cancelled. Nothing will be posted."}


@app.get("/api/drafts/{draft_id}/versions")
def api_draft_versions(request: Request, draft_id: int):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    draft = db.get_draft(draft_id, int(company["id"]))
    if draft is None:
        return JSONResponse({"ok": False, "message": "Post not found."}, status_code=404)
    return {"ok": True, "version": draft.get("version") or 1, "approval_valid": draft.get("approval_valid"),
            "published": draft.get("published"), "versions": db.list_draft_versions(draft_id, int(company["id"]))}


@app.post("/api/studio/publish")
async def api_studio_publish(request: Request, payload: StudioDraftIdPayload):
    company = await run_in_threadpool(_require_company_api, request)
    if isinstance(company, JSONResponse):
        return company
    ok, status_code, message, post_id = await _do_studio_publish(company, payload.draft_id)
    draft = await run_in_threadpool(db.get_draft, payload.draft_id, company["id"])
    if not ok:
        return JSONResponse({"ok": False, "message": message, "draft": draft}, status_code=status_code)
    return {"ok": True, "message": message, "post_id": post_id, "draft": draft, "has_image": _draft_has_image(draft)}


def _do_studio_regenerate_image(
    company: dict,
    *,
    draft_id: int,
    image_prompt: str,
    image_format: str,
    visual_style: str,
) -> tuple[bool, str, dict | None]:
    creator_id = _scoped_creator_id(company)
    draft = db.get_draft(draft_id, company["id"], created_by=creator_id)
    if draft is None:
        return False, "Generate a post before regenerating its image.", None
    if draft.get("linkedin_post_id"):
        return False, "This post is already on LinkedIn.", draft

    from video_engine.logo_system import company_logo_path, composite_logo_on_image_bytes

    provider = generate.normalize_provider(draft["provider"])
    fmt_key = image_format.strip() or draft.get("image_format") or "square"
    style_key = visual_style.strip() or draft.get("visual_style") or "auto"
    edited_prompt = image_prompt.strip()
    img_plan = None
    try:
        brand = resolve_brand_guidelines(company)
        from services import cost_book

        paid_ok, _why = cost_book.paid_allowed(int(company["id"]), cost_book.image_cost(f"paid:{provider}"))
        generate.FORCE_FREE_IMAGES.set(not paid_ok)
        if not edited_prompt:
            img_plan = generate.build_image_plan(
                company,
                draft.get("alt_text") or draft.get("caption") or "",
                caption=draft.get("caption") or "",
                image_format=fmt_key,
                visual_style=style_key,
            )
            edited_prompt = img_plan.prompt
        png_bytes, report = generate.render_image_bytes(
            edited_prompt,
            provider=provider,
            image_format=fmt_key,
            brand=brand,
            plan=img_plan,
        )
        cost_book.record_image(int(company["id"]), int(draft["id"]), generate.LAST_IMAGE_SOURCE.get(), provider,
                               str(draft.get("model") or ""))
        # One logo only: the image step already places the brand logo on the calmest corner when one is set.
        trans_logo = None if getattr(report, "logo_applied", False) else company_logo_path(company["id"])
        if trans_logo:
            png_bytes = composite_logo_on_image_bytes(png_bytes, trans_logo, corner="top_right")
        _store_draft_image(
            draft["id"],
            company["id"],
            png_bytes,
            json.dumps({**report.to_dict(), "transparent_logo_applied": bool(trans_logo)}),
            image_prompt=edited_prompt,
            image_format=fmt_key,
            visual_style=img_plan.visual_style.key if img_plan else style_key,
            approved=0,
        )
        try:  # a new picture starts without a text layer
            db.set_draft_overlay(draft["id"], company["id"], base_image_key="", overlay=None)
        except Exception:  # noqa: BLE001
            logger.debug("overlay reset skipped", exc_info=True)
        return True, "Image regenerated. Review and approve before posting.", db.get_draft(draft["id"], company["id"])
    except generate.GenerationError as exc:
        return False, f"Could not regenerate the image: {exc}", draft
    except Exception as exc:  # noqa: BLE001
        logger.exception("Image regeneration failed for draft %s", draft["id"])
        return False, f"Could not regenerate the image: {exc}", draft


class ImageTextPayload(BaseModel):
    draft_id: int
    headline: str = ""
    second_line: str = ""
    price: str = ""
    position: str = "bottom"
    size: str = "medium"


@app.post("/api/studio/image-text")
def api_studio_image_text(request: Request, payload: ImageTextPayload):
    """Text on image: change headline, second line or price over the same picture. No new picture is made and no
    image allowance is used. The result is a new version that needs approval again."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import image_text

    creator_id = _scoped_creator_id(company)
    draft = db.get_draft(payload.draft_id, company["id"], created_by=creator_id)
    if draft is None:
        return JSONResponse({"ok": False, "message": "Post not found."}, status_code=404)
    if draft.get("published"):
        return JSONResponse({"ok": False, "message": "This post is already live. Make a copy for new text."},
                            status_code=409)
    base_key = (draft.get("base_image_key") or draft.get("image_key") or "").strip()
    base_bytes = temp_storage.get_storage().get_bytes(base_key) if base_key else None
    if not base_bytes:
        base_bytes = _load_draft_image_bytes(draft)
        base_key = (draft.get("image_key") or "").strip()
    if not base_bytes:
        return JSONResponse({"ok": False, "message": "The picture is missing or expired. Make a new picture first."},
                            status_code=400)
    overlay = image_text.clean_overlay(payload.model_dump())
    warnings: list[str] = []
    offers, _facts = db.company_offers(db.get_company(int(company["id"])) or company)
    saved_prices = [str(o.get("price") or "").strip() for o in offers if str(o.get("price") or "").strip()]
    if overlay["price"] and saved_prices:
        norm = lambda v: "".join(ch for ch in v if ch.isdigit())  # noqa: E731
        if norm(overlay["price"]) not in {norm(p) for p in saved_prices}:
            warnings.append(f"The price on the picture is not one of your saved offers ({', '.join(saved_prices)}).")
    # F-03: the picture must not show a different price from the post's own brief and caption.
    if overlay["price"]:
        from services import post_facts

        pic = post_facts.price_numbers(overlay["price"])
        post_prices = post_facts.price_numbers(" ".join([str(draft.get("brief") or ""), str(draft.get("caption") or "")]))
        if pic and post_prices and not pic & post_prices:
            warnings.append("The price on the picture (" + overlay["price"] + ") is different from the price in this "
                            "post (" + ", ".join(sorted(post_prices)) + ").")
    try:
        png, render_warnings = image_text.render(base_bytes, overlay)
    except Exception as exc:  # noqa: BLE001
        logger.exception("Text on image failed for draft %s", draft["id"])
        return JSONResponse({"ok": False, "message": f"Could not place the text: {exc}"}, status_code=500)
    warnings += render_warnings
    _store_draft_image(
        draft["id"], company["id"], png,
        json.dumps({**(draft.get("quality_report") or {}), "text_overlay": overlay}),
        approved=0,
    )
    db.set_draft_overlay(draft["id"], company["id"], base_image_key=base_key,
                         overlay=overlay if any(overlay[k] for k in ("headline", "second_line", "price")) else None)
    fresh = db.get_draft(draft["id"], company["id"])
    msg = "Text updated on the same picture. Review it and approve this new version."
    return {"ok": True, "message": msg, "warnings": warnings, "draft": fresh, "has_image": _draft_has_image(fresh),
            "saved_prices": saved_prices}


@app.post("/api/studio/own-photo")
async def api_studio_own_photo(request: Request, draft_id: int = Form(), photo: UploadFile = File(...)):
    """Use the client's own photo for the post (no AI picture, no image allowance). The logo is added once."""
    company = await run_in_threadpool(_require_company_api, request)
    if isinstance(company, JSONResponse):
        return company
    import io as _io

    from PIL import Image as _Image

    from video_engine.logo_system import company_logo_path, composite_logo_on_image_bytes

    creator_id = _scoped_creator_id(company)
    draft = await run_in_threadpool(db.get_draft, draft_id, company["id"], created_by=creator_id)
    if draft is None:
        return JSONResponse({"ok": False, "message": "Post not found."}, status_code=404)
    if draft.get("published"):
        return JSONResponse({"ok": False, "message": "This post is already live."}, status_code=409)
    raw = await photo.read(12 * 1024 * 1024 + 1)
    if len(raw) > 12 * 1024 * 1024:
        return JSONResponse({"ok": False, "message": "Choose a photo under 12 MB."}, status_code=400)
    try:
        img = _Image.open(_io.BytesIO(raw))
        img.load()
        img = img.convert("RGB")
    except Exception:  # noqa: BLE001
        return JSONResponse({"ok": False, "message": "That file is not a photo Taslim can read (use JPG or PNG)."},
                            status_code=400)
    # Fit the photo to the post's format (centre crop), like the generated pictures.
    ratios = {"square": (1, 1), "portrait": (4, 5), "landscape": (1.91, 1), "story": (9, 16)}
    rw, rh = ratios.get(str(draft.get("image_format") or "square"), (1, 1))
    w, h = img.size
    target = rw / rh
    if w / h > target:
        nw = int(h * target)
        img = img.crop(((w - nw) // 2, 0, (w - nw) // 2 + nw, h))
    else:
        nh = int(w / target)
        img = img.crop((0, (h - nh) // 2, w, (h - nh) // 2 + nh))
    if img.size[0] > 1600:
        img = img.resize((1600, int(1600 * img.size[1] / img.size[0])))
    buf = _io.BytesIO()
    img.save(buf, "PNG")
    png = buf.getvalue()
    logo = company_logo_path(company["id"])
    if logo:
        png = composite_logo_on_image_bytes(png, logo, corner="top_right")
    await run_in_threadpool(lambda: _store_draft_image(
        draft["id"], company["id"], png,
        json.dumps({"source": "client_photo", "transparent_logo_applied": bool(logo)}), approved=0))
    await run_in_threadpool(lambda: db.set_draft_overlay(draft["id"], company["id"], base_image_key="", overlay=None))
    fresh = await run_in_threadpool(db.get_draft, draft["id"], company["id"])
    return {"ok": True, "message": "Your photo is in place. Add text if you like, then approve this version.",
            "draft": fresh, "has_image": _draft_has_image(fresh)}


@app.post("/studio/regenerate-image")
def studio_regenerate_image(
    request: Request,
    draft_id: int = Form(),
    image_prompt: str = Form(""),
    image_format: str = Form(""),
    visual_style: str = Form(""),
):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        if _wants_json(request):
            return JSONResponse(
                {"ok": False, "message": "Register or log in before regenerating."},
                status_code=401,
            )
        return company
    ok, msg, _draft = _do_studio_regenerate_image(
        company,
        draft_id=draft_id,
        image_prompt=image_prompt,
        image_format=image_format,
        visual_style=visual_style,
    )
    return _publish_result(request, msg, ok=ok)


@app.post("/api/studio/regenerate-image")
def api_studio_regenerate_image(request: Request, payload: StudioRegeneratePayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    ok, msg, draft = _do_studio_regenerate_image(
        company,
        draft_id=payload.draft_id,
        image_prompt=payload.image_prompt,
        image_format=payload.image_format,
        visual_style=payload.visual_style,
    )
    if not ok:
        return JSONResponse({"ok": False, "message": msg}, status_code=400)
    return {"ok": True, "message": msg, "draft": draft, "has_image": _draft_has_image(draft)}


@app.get("/media/{draft_id}")
def media(request: Request, draft_id: int, download: bool = False):
    company_id = _company_id(request)
    if not company_id:
        return RedirectResponse("/login", status_code=303)
    draft = db.get_draft(draft_id, company_id)
    if draft is None or draft.get("image_status") == temp_storage.STATUS_DELETED:
        return RedirectResponse(_back_to(request), status_code=303)
    key = (draft.get("image_key") or "").strip()
    if key:
        storage = temp_storage.get_storage()
        local_p = storage.local_path(key)
        if local_p is not None:
            if download:
                return FileResponse(local_p, media_type="image/png", filename=f"taslim-post-{draft_id}.png")
            return FileResponse(local_p, media_type="image/png")
        blob = storage.get_bytes(key)
        if blob is not None:
            headers = (
                {"Content-Disposition": f'attachment; filename="taslim-post-{draft_id}.png"'}
                if download
                else {}
            )
            return Response(content=blob, media_type="image/png", headers=headers)
        return RedirectResponse(_back_to(request), status_code=303)
    path = Path(draft["image_path"]) if draft.get("image_path") else None
    if not path or not path.is_file():
        return RedirectResponse(_back_to(request), status_code=303)
    if download:
        return FileResponse(path, media_type="image/png", filename=f"taslim-post-{draft_id}.png")
    return FileResponse(path, media_type="image/png")


@app.get("/profile")
def profile() -> Response:
    return _spa_response()


@app.get("/api/profile")
def api_profile_get(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {
        "ok": True,
        "company": _public_company(company),
        "linkedin": _public_linkedin(db.get_linkedin(company["id"])),
        "linkedin_ready": linkedin.configured(),
        "theme_css": theme.theme_css(company),
        "theme_color": theme.theme_color(company),
    }


@app.post("/profile")
def profile_save(
    request: Request,
    company_name: str = Form(),
    what_they_do: str = Form(),
    audience: str = Form(),
    offer: str = Form(),
    proof: str = Form(),
    voice: str = Form(),
    brand_colors: str = Form(),
    website: str = Form(""),
):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    profile_data = _profile_values(
        company_name, what_they_do, audience, offer, proof, voice, brand_colors, website
    )
    if isinstance(profile_data, str):
        _flash(request, profile_data)
        return RedirectResponse("/profile", status_code=303)
    db.update_company(company["id"], **profile_data)
    _flash(request, "Profile saved.", "ok")
    return RedirectResponse("/profile", status_code=303)


@app.post("/api/profile")
def api_profile_save(request: Request, payload: ProfilePayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    profile_data = _profile_values(
        payload.company_name,
        payload.what_they_do,
        payload.audience,
        payload.offer,
        payload.proof,
        payload.voice,
        payload.brand_colors,
        payload.website,
    )
    if isinstance(profile_data, str):
        return JSONResponse({"ok": False, "message": profile_data}, status_code=400)
    staff = bool(company.get("is_admin") or company.get("is_super_admin") or request.session.get("impersonator_id")
                 or request.session.get("user_role") in ("super_admin", "company_admin"))
    if not staff:
        # The registered company name is locked for clients (it is tied to the license); staff can change it.
        profile_data["company_name"] = company.get("company_name") or profile_data.get("company_name")
    db.update_company(company["id"], **profile_data)
    if payload.business_lines is not None:
        try:
            db.set_profile_extra(int(company["id"]), {"business_lines": _clean_business_lines(payload.business_lines)})
        except Exception:  # noqa: BLE001
            logger.warning("Business lines not saved", exc_info=True)
    if any(v is not None for v in (payload.business_type, payload.languages, payload.objective,
                                   payload.blocked_wording)):
        current = db.profile_extra(company)
        blocked = current["blocked_wording"] if payload.blocked_wording is None else [
            w.strip()[:60] for w in payload.blocked_wording.replace("\n", ",").split(",") if w.strip()][:40]
        try:
            db.set_profile_extra(int(company["id"]), {
                "business_type": (payload.business_type if payload.business_type is not None
                                  else current["business_type"])[:80],
                "languages": [x for x in (payload.languages if payload.languages is not None
                                          else current["languages"]) if x in ("en", "ar")],
                "objective": (payload.objective if payload.objective is not None else current["objective"])[:200],
                "blocked_wording": blocked,
            })
        except Exception:  # noqa: BLE001
            logger.warning("Profile extras not saved (run migrations)", exc_info=True)
    updated = db.get_company(company["id"])
    _sync_brand_kit_from_profile(updated)
    return {
        "ok": True,
        "message": "Profile saved.",
        "company": _public_company(updated),
        "theme_css": theme.theme_css(updated),
        "theme_color": theme.theme_color(updated),
    }


# ---------- Social account connections (OAuth "Connect" buttons) and admin Platform setup ----------
#
# Every client company connects its own accounts through the shared developer apps that the workspace admin
# registers on /integrations. Tokens are stored per company (encrypted); a company only ever sees, uses or
# disconnects its own connections. The flow logic lives in video/social/oauth.py.

_RETURN_TARGETS = {"/accounts", "/integrations", "/create?platform=linkedin"}


_LOOPBACK_HOSTS = {"127.0.0.1", "::1", "localhost"}


def _canonical_public_url() -> str:
    from video.social.apps import base_url

    return base_url(None)


def _is_trusted_proxy_client(request: Request) -> bool:
    """Trust forwarded headers only from the local IIS ARR reverse proxy."""
    client = getattr(request, "client", None)
    host = (getattr(client, "host", "") or "").strip().lower()
    return host in _LOOPBACK_HOSTS


def _host_only(netloc: str) -> str:
    s = (netloc or "").strip().lower()
    if s.startswith("["):
        return s.split("]", 1)[0].lstrip("[")
    return s.split(":", 1)[0]


def _request_base(request: Request) -> str:
    from urllib.parse import urlsplit

    if _is_trusted_proxy_client(request):
        xfh = (request.headers.get("x-forwarded-host") or "").split(",", 1)[0].strip()
        if xfh:
            xfp = (request.headers.get("x-forwarded-proto") or "").split(",", 1)[0].strip().lower()
            proto = xfp if xfp in ("http", "https") else (request.url.scheme or "https")
            return f"{proto}://{xfh}".rstrip("/")
        raw_host = (request.headers.get("host") or request.url.netloc or "").strip()
        if _host_only(raw_host) in _LOOPBACK_HOSTS:
            canonical = _canonical_public_url()
            if canonical:
                parsed = urlsplit(canonical)
                if parsed.scheme in ("http", "https") and parsed.netloc:
                    return f"{parsed.scheme}://{parsed.netloc}"
    return str(request.base_url).rstrip("/")


def _oauth_default_return(app: str) -> str:
    return "/create?platform=linkedin" if app == "linkedin" else "/accounts"


def _safe_return(value: str | None, app: str) -> str:
    return value if value in _RETURN_TARGETS else _oauth_default_return(app)


def _callback_host_url(request: Request, redirect: str, extra_query: str = "") -> str | None:
    """The platform returns the browser to the redirect URL's host, and the session cookie is per host.

    Trusts ``X-Forwarded-Host`` only from the local IIS reverse proxy. When IIS ARR rewrites ``Host`` to a
    loopback backend address (e.g. ``127.0.0.1:8090``) without setting ``X-Forwarded-Host``, honors the
    configured canonical ``PUBLIC_BASE_URL`` / ``PRODUCTION_URL`` so valid requests do not hit a false-positive
    ``hostfix=1`` loop while genuine foreign origins remain rejected.
    """
    from urllib.parse import urlsplit

    try:
        target = urlsplit(redirect)
    except ValueError:
        return None
    if not target.scheme or not target.netloc:
        return None
    target_netloc = target.netloc.lower()
    raw_host = (request.headers.get("host") or request.url.netloc or "").strip()
    if _is_trusted_proxy_client(request):
        xfh = (request.headers.get("x-forwarded-host") or "").split(",", 1)[0].strip()
        current = xfh or raw_host
    else:
        current = raw_host
    if current.lower() == target_netloc:
        return None
    # Loopback backend behind IIS ARR with matching canonical PUBLIC_BASE_URL / PRODUCTION_URL
    if _is_trusted_proxy_client(request) and _host_only(current) in _LOOPBACK_HOSTS:
        canonical = _canonical_public_url()
        if canonical:
            can = urlsplit(canonical)
            if can.scheme.lower() == target.scheme.lower() and can.netloc.lower() == target_netloc:
                return None
    return f"{target.scheme}://{target.netloc}{request.url.path}?hostfix=1{extra_query}"


def _connect_path(app: str) -> str:
    return "/auth/linkedin" if app == "linkedin" else f"/auth/{app}/connect"


_AFTER_LOGIN_ALLOWED = {_connect_path(a) for a in social_apps.APP_KEYS} | {"/auth/meta/start", "/auth/x/start", "/auth/tiktok/start"}


def _start_connect(request: Request, app: str, hostfix: int, next_url: str | None):
    name = social_apps.SPECS[app].display_name
    return_to = _safe_return(next_url, app)
    creds = social_apps.get_credentials(app, request_base=_request_base(request))
    if creds is not None:
        extra = f"&next={return_to}" if next_url and return_to != _oauth_default_return(app) else ""
        other_host = _callback_host_url(request, creds.redirect_uri, extra)
        if app == "tiktok" and other_host:
            from urllib.parse import urlsplit
            import html as _html

            parts = urlsplit(creds.redirect_uri)
            origin = f"{parts.scheme}://{parts.netloc}"
            safe_origin = _html.escape(origin, quote=True)
            return HTMLResponse(
                f"<!doctype html><html><body style='font-family:sans-serif;padding:2rem;max-width:560px;margin:auto'>"
                f"<h2>Open Taslim on the TikTok callback address</h2>"
                f"<p>Open Taslim at <a href='{safe_origin}/accounts'>{safe_origin}</a> to connect TikTok.</p>"
                f"</body></html>",
                status_code=200,
            )
        if other_host and not hostfix:
            return RedirectResponse(other_host, status_code=303)
        if other_host:
            # Already redirected once and the host still differs (e.g. a proxy rewrites Host): explain
            # instead of looping.
            _flash(
                request,
                f"{name} sends you back to {creds.redirect_uri}, which is a different address from the one this "
                "page is open on, so the connection can't be completed here. Open the app at that address (or "
                "ask your admin to update the redirect URL under Platform setup) and try Connect again.",
            )
            return RedirectResponse(return_to, status_code=303)
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        if hostfix:
            # We just moved the user to the callback host, where they aren't signed in yet.
            request.session["after_login"] = _connect_path(app)
            _flash(
                request,
                f"To connect {name}, log in on this address. {name} returns you here after you approve access.",
                "ok",
            )
        return company
    from services.entitlements import check_platform_quota

    quota = check_platform_quota(company, target_platform=app)
    if not quota.allowed:
        _flash(request, quota.reason)
        return RedirectResponse(return_to, status_code=303)
    if creds is None:
        if company.get("is_admin"):
            _flash(request, f"{name} isn't set up yet. Add its app details under Platform setup first.")
        else:
            _flash(request, f"{name} isn't set up yet. Ask your workspace admin to set it up.")
        return RedirectResponse(return_to, status_code=303)
    try:
        state, url = social_oauth.start(app, company["id"], return_to=return_to, request_base=_request_base(request))
    except social_oauth.OAuthFlowError as exc:
        _flash(request, str(exc))
        return RedirectResponse(return_to, status_code=303)
    # Bind the state to THIS browser session: a forwarded authorize URL can't attach someone else's
    # account to this company (OAuth login-CSRF / account linking attack).
    request.session[f"oauth_state_{app}"] = state
    return RedirectResponse(url, status_code=302)


def _finish_connect(
    request: Request,
    app: str,
    code: str | None,
    state: str | None,
    error: str | None,
    error_description: str | None,
):
    name = social_apps.SPECS[app].display_name
    expected_state = str(request.session.pop(f"oauth_state_{app}", "") or "")
    record = db.pop_oauth_state_record(state) if state else None
    return_to = _safe_return((record or {}).get("return_to"), app)
    if error:
        reason = (error_description or error or "").replace("+", " ")[:200]
        if error in ("access_denied", "user_denied", "user_cancelled") or "denied" in error.lower():
            _flash(request, f"{name} connection was cancelled. Nothing was changed.")
        else:
            _flash(request, f"{name} connection failed: {reason}")
        return RedirectResponse(return_to, status_code=303)
    session_company = _company_id(request)
    if app == "tiktok":
        invalid_state = (
            not code
            or record is None
            or record["platform"] != app
            or (expected_state and not secrets.compare_digest(expected_state, str(state)))
            or (session_company is not None and int(session_company) != int(record["company_id"]))
        )
    else:
        invalid_state = (
            not code
            or record is None
            or record["platform"] != app
            or not expected_state
            or not secrets.compare_digest(expected_state, str(state))
            or session_company is None
            or int(session_company) != int(record["company_id"])
        )
    if invalid_state:
        _flash(request, f"That {name} login expired or was started from another session. Try Connect again.")
        return RedirectResponse(return_to, status_code=303)
    try:
        message = social_oauth.finish(
            app, int(record["company_id"]), code, record.get("code_verifier") or "", request_base=_request_base(request)
        )
    except social_oauth.OAuthFlowError as exc:
        _flash(request, str(exc))
        return RedirectResponse(return_to, status_code=303)
    except Exception as exc:  # noqa: BLE001 — network timeouts must not become a 500 page
        logger.exception("%s OAuth exchange failed", name)
        _flash(request, f"{name} callback processing failed ({type(exc).__name__}). Please try Connect again.")
        return RedirectResponse(return_to, status_code=303)
    _flash(request, message, "ok")
    return RedirectResponse(return_to, status_code=303)


def _known_app(app: str) -> str | None:
    app = (app or "").strip().lower()
    return app if app in social_apps.SPECS else None


@app.get("/auth/linkedin")
def auth_linkedin(request: Request, hostfix: int = 0, next: str | None = None):  # noqa: A002
    return _start_connect(request, "linkedin", hostfix, next)


@app.get("/auth/callback")
def auth_callback(
    request: Request,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
):
    """Legacy LinkedIn redirect URL (LINKEDIN_REDIRECT_URI=.../auth/callback keeps working)."""
    return _finish_connect(request, "linkedin", code, state, error, error_description)


@app.get("/auth/meta/start")
def auth_meta_start(request: Request, hostfix: int = 0, next: str | None = None):  # noqa: A002
    return _start_connect(request, "meta", hostfix, next)


@app.get("/auth/x/start")
def auth_x_start(request: Request, hostfix: int = 0, next: str | None = None):  # noqa: A002
    return _start_connect(request, "x", hostfix, next)


@app.get("/auth/tiktok/start")
def auth_tiktok_start(request: Request, hostfix: int = 0, next: str | None = None):  # noqa: A002
    return _start_connect(request, "tiktok", hostfix, next)


@app.get("/auth/{app_key}/connect")
def auth_connect(request: Request, app_key: str, hostfix: int = 0, next: str | None = None):  # noqa: A002
    known = _known_app(app_key)
    if known is None:
        return RedirectResponse("/accounts", status_code=303)
    return _start_connect(request, known, hostfix, next)


@app.get("/auth/{app_key}/callback")
def auth_platform_callback(
    request: Request,
    app_key: str,
    code: str | None = None,
    state: str | None = None,
    error: str | None = None,
    error_description: str | None = None,
):
    known = _known_app(app_key)
    if known is None:
        return RedirectResponse("/accounts", status_code=303)
    return _finish_connect(request, known, code, state, error, error_description)


@app.post("/auth/{app_key}/choose")
def auth_choose_account(
    request: Request,
    app_key: str,
    choice_id: str = Form(),
    include_instagram: str = Form(""),
):
    """Second step for Meta (which Facebook Page) and LinkedIn (which LinkedIn Page)."""
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    known = _known_app(app_key)
    if known not in ("meta", "linkedin"):
        return RedirectResponse("/accounts", status_code=303)
    try:
        message = social_oauth.choose_pending(
            company["id"], known, choice_id, include_instagram=include_instagram in ("1", "on", "true")
        )
    except social_oauth.OAuthFlowError as exc:
        _flash(request, str(exc))
        return RedirectResponse("/accounts", status_code=303)
    _flash(request, message, "ok")
    return RedirectResponse("/accounts", status_code=303)


@app.post("/auth/{app_key}/choose/cancel")
def auth_choose_cancel(request: Request, app_key: str):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    known = _known_app(app_key)
    if known:
        social_oauth.clear_pending(company["id"], known)
    return RedirectResponse("/accounts", status_code=303)


@app.post("/auth/disconnect")
def auth_disconnect(request: Request, next: str = Form("")) -> RedirectResponse:  # noqa: A002
    company_id = _company_id(request)
    if company_id:
        db.clear_linkedin(company_id)
        _flash(request, "LinkedIn disconnected.", "ok")
    return RedirectResponse(_safe_return(next, "linkedin"), status_code=303)


@app.get("/api/accounts")
def api_accounts_get(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {
        "ok": True,
        "company": _public_company(company),
        "linkedin": _public_linkedin(db.get_linkedin(company["id"])),
        "linkedin_ready": linkedin.configured(),
        "cards": social_oauth.account_cards(company["id"]),
        "pending": social_oauth.pending_choices(company["id"]),
        "x_accounts": social_oauth.list_x_accounts(company["id"]),
        "tiktok_settings": social_apps.tiktok_settings(),
        "is_admin": bool(company.get("is_admin")),
        "flash": _pop_flash(request),
    }


def _sync_brand_kit_from_profile(company: dict | None) -> None:
    """F-33: one brand record. Colours and website are entered once, on the profile; the brand kit used for
    logos, end cards and captions follows them."""
    if not company:
        return
    try:
        kit = db.get_brand_kit(int(company["id"])) or {}
        raw = str(company.get("brand_colors") or "")
        colours = [c.strip() for c in raw.replace(";", ",").split(",") if c.strip()]
        db.upsert_brand_kit(
            int(company["id"]),
            display_name=str(kit.get("display_name") or company.get("company_name") or ""),
            primary_colour=colours[0] if colours else str(kit.get("primary_colour") or ""),
            secondary_colour=colours[1] if len(colours) > 1 else str(kit.get("secondary_colour") or ""),
            website=str(company.get("website") or kit.get("website") or ""),
            email=str(kit.get("email") or ""),
            phone=str(kit.get("phone") or ""),
            cta_text=str(kit.get("cta_text") or ""),
        )
    except Exception:  # noqa: BLE001
        logger.debug("Brand kit sync skipped", exc_info=True)


class ChannelTestPayload(BaseModel):
    platform: str


@app.post("/api/channels/test")
def api_channel_test(request: Request, payload: ChannelTestPayload):
    """D-09 publishing test: checks the saved sign-in with the platform without posting anything."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import channel_checks

    return channel_checks.test_connection(int(company["id"]), payload.platform)


@app.get("/api/drafts/{draft_id}/performance")
def api_draft_performance(request: Request, draft_id: int):
    """Likes, comments and shares of each live channel of a post, where the platform gives them."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import channel_checks

    draft = db.get_draft(draft_id, int(company["id"]))
    if draft is None:
        return JSONResponse({"ok": False, "message": "Post not found."}, status_code=404)
    out = {}
    for plat, info in (draft.get("published") or {}).items():
        out[plat] = channel_checks.post_performance(int(company["id"]), plat, str((info or {}).get("post_id") or ""))
    return {"ok": True, "performance": out}


def _extend_media_expiry() -> None:
    from video.storage import compute_video_expiry_iso

    img_exp = temp_storage.compute_expiry_iso()
    vid_exp = compute_video_expiry_iso()
    with db.session() as conn:
        conn.execute(
            "UPDATE drafts SET image_expires_at = ? WHERE image_key IS NOT NULL AND deleted_at IS NULL "
            "AND COALESCE(image_status, '') NOT IN ('EXPIRED', 'DELETED')",
            (img_exp,),
        )
        conn.execute("UPDATE video_jobs SET expires_at = ? WHERE status = 'COMPLETED'", (vid_exp,))
        conn.execute("UPDATE video_assets SET expires_at = ? WHERE COALESCE(status, '') <> 'DELETED'", (vid_exp,))


class UiTranslatePayload(BaseModel):
    texts: list[str] = []


@app.get("/api/i18n/ar")
def api_ui_translations():
    """Every Arabic interface translation made so far, loaded once when the Arabic interface starts."""
    from services import ui_translate

    return {"ok": True, "t": ui_translate.all_cached()}


@app.post("/api/i18n/ar")
def api_ui_translate(request: Request, payload: UiTranslatePayload):
    """Arabic for interface text the built-in dictionary does not cover (cached; signed-in users only trigger
    new translations, the sign-in page gets what is already cached)."""
    from services import ui_translate

    signed_in = bool(request.session.get("company_id") or request.session.get("user_id"))
    texts = [str(t)[:ui_translate.MAX_LEN] for t in (payload.texts or [])][: ui_translate.MAX_BATCH]
    return {"ok": True, "t": ui_translate.translate(texts, allow_model=signed_in)}


@app.get("/api/channels/readiness")
def api_channel_readiness(request: Request):
    """Which channels really publish automatically, and what is missing for the others."""
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    from services import channel_readiness

    return {"ok": True, "channels": channel_readiness.for_company(int(company["id"]))}


@app.get("/api/social/tiktok/creator-info")
def api_tiktok_creator_info(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    try:
        return social_service.get_tiktok_creator_info(company["id"])
    except (social_service.SocialAuthError, social_service.SocialPublishingError) as exc:
        status_code = 401 if isinstance(exc, social_service.SocialAuthError) else 400
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=status_code)


@app.post("/api/accounts/x/check")
def api_accounts_x_check(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return social_oauth.check_x_connection(company["id"])


@app.get("/api/accounts/x/list")
def api_accounts_x_list(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {"ok": True, "accounts": social_oauth.list_x_accounts(company["id"])}


@app.post("/api/accounts/x/select")
async def api_accounts_x_select(request: Request):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    body = await request.json()
    try:
        return social_oauth.select_x_account(company["id"], str((body or {}).get("account_id") or ""))
    except social_oauth.OAuthFlowError as exc:
        return JSONResponse({"ok": False, "error": str(exc)}, status_code=400)


@app.post("/api/accounts/choose/{app_key}")
def api_accounts_choose(request: Request, app_key: str, payload: AccountChoosePayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    known = _known_app(app_key)
    if known not in ("meta", "linkedin"):
        return JSONResponse({"ok": False, "message": "Unsupported account selection."}, status_code=400)
    try:
        message = social_oauth.choose_pending(
            company["id"], known, payload.choice_id, include_instagram=payload.include_instagram
        )
    except social_oauth.OAuthFlowError as exc:
        return JSONResponse({"ok": False, "message": str(exc)}, status_code=400)
    return {"ok": True, "message": message}


@app.post("/api/accounts/choose/{app_key}/cancel")
def api_accounts_choose_cancel(request: Request, app_key: str):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    known = _known_app(app_key)
    if known:
        social_oauth.clear_pending(company["id"], known)
    return {"ok": True, "message": "Cancelled."}


def _do_accounts_disconnect(company: dict, platform: str) -> tuple[bool, str]:
    cards = {c["platform"]: c for c in social_oauth.account_cards(company["id"])}
    if platform == "linkedin_personal":
        db.clear_linkedin(company["id"])
    elif platform in social_apps.PLATFORM_APP:
        if platform == "twitter_x":
            social_oauth.revoke_x_token(company["id"])
        elif platform == "tiktok":
            social_oauth.revoke_tiktok_token(company["id"])
        with db.session() as conn:
            # company_id in the WHERE clause: a company can only ever remove its own connection.
            conn.execute(
                "DELETE FROM social_connections WHERE company_id = ? AND platform = ?", (company["id"], platform)
            )
    else:
        return False, "Unknown platform."
    label = cards.get(platform, {}).get("label") or platform
    return True, f"{label} disconnected."


@app.post("/accounts/disconnect")
def accounts_disconnect(request: Request, platform: str = Form()):
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    ok, msg = _do_accounts_disconnect(company, platform)
    _flash(request, msg, "ok" if ok else "error")
    return RedirectResponse("/accounts", status_code=303)


@app.post("/api/accounts/disconnect")
def api_accounts_disconnect(request: Request, payload: AccountDisconnectPayload):
    company = _require_company_api(request)
    if isinstance(company, JSONResponse):
        return company
    ok, msg = _do_accounts_disconnect(company, payload.platform)
    if not ok:
        return JSONResponse({"ok": False, "message": msg}, status_code=400)
    return {"ok": True, "message": msg}


def _require_admin(request: Request) -> dict | RedirectResponse:
    company = _require_company(request)
    if isinstance(company, RedirectResponse):
        return company
    if not company.get("is_admin"):
        _flash(request, "Only your workspace admin can open Platform setup.")
        return RedirectResponse("/accounts", status_code=303)
    return company


def _serialize_admin_apps(request: Request) -> list[dict]:
    from dataclasses import asdict

    apps = social_apps.admin_summary(_request_base(request))
    return [{**a, "spec": asdict(a["spec"])} for a in apps]


@app.get("/integrations")
def integrations_page() -> Response:
    return _spa_response()


@app.get("/api/integrations")
def api_integrations_get(request: Request):
    company = _require_admin_api(request)
    if isinstance(company, JSONResponse):
        return company
    return {
        "ok": True,
        "company": _public_company(company),
        "apps": _serialize_admin_apps(request),
        "flash": _pop_flash(request),
    }


@app.post("/integrations/{app_key}")
async def integrations_save(request: Request, app_key: str):
    company = await run_in_threadpool(_require_admin, request)
    if isinstance(company, RedirectResponse):
        return company
    known = _known_app(app_key)
    if known is None:
        return RedirectResponse("/integrations", status_code=303)
    form = await request.form()
    extra = {f.name: form.get(f.name) for f in social_apps.SPECS[known].extra_fields}
    try:
        await run_in_threadpool(
            social_apps.save_credentials,
            known,
            client_id=str(form.get("client_id") or ""),
            client_secret=str(form.get("client_secret") or ""),
            redirect_uri=str(form.get("redirect_uri") or ""),
            extra=extra,
            updated_by=int(company["id"]),
        )
    except ValueError as exc:
        _flash(request, f"{social_apps.SPECS[known].display_name}: {exc}")
        return RedirectResponse(f"/integrations#app-{known}", status_code=303)
    _flash(request, f"{social_apps.SPECS[known].display_name} saved. Client companies can now connect.", "ok")
    return RedirectResponse(f"/integrations#app-{known}", status_code=303)


@app.post("/api/integrations/{app_key}")
async def api_integrations_save(request: Request, app_key: str, payload: IntegrationSavePayload):
    company = await run_in_threadpool(_require_admin_api, request)
    if isinstance(company, JSONResponse):
        return company
    known = _known_app(app_key)
    if known is None:
        return JSONResponse({"ok": False, "message": "Unknown integration."}, status_code=404)
    extra = {
        f.name: ("1" if payload.extra.get(f.name) is True else payload.extra.get(f.name))
        for f in social_apps.SPECS[known].extra_fields
    }
    try:
        await run_in_threadpool(
            social_apps.save_credentials,
            known,
            client_id=payload.client_id,
            client_secret=payload.client_secret,
            redirect_uri=payload.redirect_uri,
            extra=extra,
            updated_by=int(company["id"]),
        )
    except ValueError as exc:
        return JSONResponse({"ok": False, "message": f"{social_apps.SPECS[known].display_name}: {exc}"}, status_code=400)
    return {
        "ok": True,
        "message": f"{social_apps.SPECS[known].display_name} saved. Client companies can now connect.",
    }


@app.post("/integrations/{app_key}/remove")
def integrations_remove(request: Request, app_key: str):
    company = _require_admin(request)
    if isinstance(company, RedirectResponse):
        return company
    known = _known_app(app_key)
    if known:
        social_apps.clear_credentials(known)
        _flash(request, f"{social_apps.SPECS[known].display_name} app details removed.", "ok")
    return RedirectResponse("/integrations", status_code=303)


@app.post("/api/integrations/{app_key}/remove")
def api_integrations_remove(request: Request, app_key: str):
    company = _require_admin_api(request)
    if isinstance(company, JSONResponse):
        return company
    known = _known_app(app_key)
    if known is None:
        return JSONResponse({"ok": False, "message": "Unknown integration."}, status_code=404)
    social_apps.clear_credentials(known)
    return {"ok": True, "message": f"{social_apps.SPECS[known].display_name} app details removed."}
