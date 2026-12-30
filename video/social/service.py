"""Multi-platform video publishing orchestration, encrypted connections, and idempotency."""

from __future__ import annotations

from video.social.post_format import format_post
import json
import os
import logging
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Callable

import httpx

import db
from video import jobs, storage
from video.composer import ProbeResult, probe_media_file
from video.social.base import (
    PLATFORM_CAPABILITIES,
    SocialAuthError,
    SocialPublishRequest,
    SocialPublishResult,
    SocialPublishingError,
)
from video.social.compatibility import validate_video_for_platform
from video.social.crypto import decrypt_token, encrypt_token, needs_reencryption
from video.social.publishers import get_publisher

logger = logging.getLogger("postroom.video.social.service")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# --- Signed public video links (Instagram's Graph API downloads the video from a public HTTPS URL) ---

def _public_link_key() -> bytes | None:
    import os

    secret = os.getenv("TOKEN_ENCRYPTION_KEY", "").strip() or os.getenv("SESSION_SECRET", "").strip()
    return secret.encode("utf-8") if secret else None


def public_base_url() -> str | None:
    """PUBLIC_BASE_URL (or PRODUCTION_URL) when it is an https:// address the platforms can reach."""
    import os

    for name in ("PUBLIC_BASE_URL", "PRODUCTION_URL"):
        val = os.getenv(name, "").strip().rstrip("/")
        if val.startswith("https://") and "your-domain.com" not in val:
            return val
    return None


_NGROK_CACHE: dict[str, Any] = {"url": None, "fetched_at": 0.0}


def detect_ngrok_https_url(*, force: bool = False) -> str | None:
    """Poll http://127.0.0.1:4040/api/tunnels (cached 60s) when NGROK_AUTODETECT=1."""
    import os
    import time

    if os.getenv("NGROK_AUTODETECT", "").strip().lower() not in ("1", "true", "yes"):
        return None
    now = time.monotonic()
    if not force and (now - float(_NGROK_CACHE.get("fetched_at") or 0.0)) < 60.0:
        return _NGROK_CACHE.get("url")
    found: str | None = None
    try:
        resp = httpx.get("http://127.0.0.1:4040/api/tunnels", timeout=2.0)
        if resp.status_code == 200:
            for t in (resp.json() or {}).get("tunnels") or []:
                pub = str(t.get("public_url") or "").strip().rstrip("/")
                if pub.startswith("https://"):
                    found = pub
                    break
    except Exception:
        found = None
    _NGROK_CACHE["url"] = found
    _NGROK_CACHE["fetched_at"] = now
    return found


def active_media_url_source() -> dict[str, str | None]:
    """Report which public media URL source is active (without touching PUBLIC_BASE_URL)."""
    import os

    backend = os.getenv("STORAGE_BACKEND", "local").strip().lower()
    s3_base = os.getenv("S3_PUBLIC_BASE_URL", "").strip().rstrip("/")
    if backend == "s3" and s3_base.startswith("https://"):
        return {"source": "s3", "base_url": s3_base}

    media_base = os.getenv("PUBLIC_MEDIA_BASE_URL", "").strip().rstrip("/")
    if media_base.startswith("https://"):
        return {"source": "public_media_base_url", "base_url": media_base}

    ngrok_url = detect_ngrok_https_url()
    if ngrok_url:
        return {"source": "ngrok", "base_url": ngrok_url}

    pub_base = public_base_url()
    if pub_base:
        return {"source": "public_base_url", "base_url": pub_base}

    return {"source": "none", "base_url": None}


def _sign_media_token(media_key: str, exp: int) -> tuple[str, str]:
    import base64
    import hashlib
    import hmac

    payload = f"{media_key}|{exp}".encode("utf-8")
    tok = base64.urlsafe_b64encode(payload).decode("ascii").rstrip("=")
    key = _public_link_key() or b"dev-media-signing-key"
    sig = hmac.new(key, tok.encode("ascii"), hashlib.sha256).hexdigest()
    return tok, sig


def verify_media_token(token: str, sig: str) -> str | None:
    """Verify HMAC token for /api/media/public/{token}?sig=... and return media_key if valid."""
    import base64
    import hashlib
    import hmac
    import time

    if not token or not sig:
        return None
    key = _public_link_key() or b"dev-media-signing-key"
    expected = hmac.new(key, token.encode("ascii"), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expected, str(sig)):
        return None
    try:
        padded = token + "=" * (-len(token) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode("ascii")).decode("utf-8")
        media_key, exp_s = decoded.rsplit("|", 1)
        if int(exp_s) < int(time.time()):
            return None
        return media_key
    except Exception:
        return None


def signed_public_media_key_url(media_key: str, *, ttl_seconds: int = 3600) -> str | None:
    """Return a signed /api/media/public/{token} URL if a public base URL is active, else None."""
    import time

    src = active_media_url_source()
    base = src.get("base_url")
    if not base or src.get("source") == "none":
        return None
    if src.get("source") == "s3":
        return f"{base}/{media_key.lstrip('/')}"
    exp = int(time.time()) + max(300, int(ttl_seconds))
    tok, sig = _sign_media_token(media_key, exp)
    return f"{base}/api/media/public/{tok}?sig={sig}"


def get_public_media_url(media_key: str, *, ttl_seconds: int = 24 * 3600) -> str:
    """Resolve a publicly reachable HTTPS URL for ``media_key`` in strict priority order:
    1. STORAGE_BACKEND=s3 + S3_PUBLIC_BASE_URL
    2. PUBLIC_MEDIA_BASE_URL -> signed /api/media/public/{token}
    3. NGROK_AUTODETECT=1 -> http://127.0.0.1:4040/api/tunnels -> signed /api/media/public/{token}
    4. Fail fast with SocialPublishingError.
    """
    import time

    src = active_media_url_source()
    source = src["source"]
    base = src["base_url"]
    if source == "s3" and base:
        clean_key = media_key.lstrip("/")
        return f"{base}/{clean_key}"
    if source in ("public_media_base_url", "ngrok", "public_base_url") and base:
        exp = int(time.time()) + max(300, int(ttl_seconds))
        tok, sig = _sign_media_token(media_key, exp)
        return f"{base}/api/media/public/{tok}?sig={sig}"
    raise SocialPublishingError(
        "No public media URL source configured. Set S3_PUBLIC_BASE_URL, PUBLIC_MEDIA_BASE_URL, or NGROK_AUTODETECT=1."
    )


def _public_sig(job_id: int, company_id: int, exp: int) -> str:
    import hashlib
    import hmac

    key = _public_link_key() or b""
    return hmac.new(key, f"pubvideo:{job_id}:{company_id}:{exp}".encode(), hashlib.sha256).hexdigest()


def signed_public_video_url(job_id: int, company_id: int, *, ttl_seconds: int = 3 * 3600) -> str | None:
    """Short-lived, unguessable link to one job's MP4. None if no public base URL or signing key is set."""
    import time

    base = public_base_url()
    if not base or not _public_link_key():
        return None
    exp = int(time.time()) + max(300, int(ttl_seconds))
    return f"{base}/api/video/public/{int(job_id)}?exp={exp}&sig={_public_sig(int(job_id), int(company_id), exp)}"


def verify_public_video_signature(job_id: int, company_id: int, exp: int, sig: str) -> bool:
    import hmac
    import time

    if not _public_link_key() or int(exp) < int(time.time()):
        return False
    return hmac.compare_digest(_public_sig(int(job_id), int(company_id), int(exp)), str(sig or ""))


def _public_image_sig(draft_id: int, company_id: int, exp: int) -> str:
    import hashlib
    import hmac

    key = _public_link_key() or b""
    return hmac.new(key, f"pubimage:{draft_id}:{company_id}:{exp}".encode(), hashlib.sha256).hexdigest()


def _public_media_base() -> str | None:
    """Base URL social platforms can download media from: PUBLIC_MEDIA_BASE_URL, then a running ngrok tunnel,
    then PUBLIC_BASE_URL (never localhost, which Meta / TikTok cannot reach)."""
    import os

    cand = os.getenv("PUBLIC_MEDIA_BASE_URL", "").strip().rstrip("/")
    if cand.startswith("https://"):
        return cand
    try:
        ng = detect_ngrok_https_url()
    except Exception:  # noqa: BLE001
        ng = None
    if ng:
        return ng.rstrip("/")
    base = public_base_url()
    if base and "localhost" not in base and "127.0.0.1" not in base:
        return base
    return None


def signed_public_image_url(draft_id: int, company_id: int, *, ttl_seconds: int = 3 * 3600) -> str | None:
    """Short-lived, unguessable link to a draft's image. None if no public base URL or signing key is set."""
    import time

    base = _public_media_base()
    if not base or not _public_link_key():
        return None
    exp = int(time.time()) + max(300, int(ttl_seconds))
    return f"{base}/api/media/public/{int(draft_id)}?exp={exp}&sig={_public_image_sig(int(draft_id), int(company_id), exp)}"


def verify_public_image_signature(draft_id: int, company_id: int, exp: int, sig: str) -> bool:
    import hmac
    import time

    if not _public_link_key() or int(exp) < int(time.time()):
        return False
    return hmac.compare_digest(_public_image_sig(int(draft_id), int(company_id), int(exp)), str(sig or ""))


def resolve_public_job_video(job_id: int) -> Path | None:
    """Locate the publishable MP4 for a job (used by the signed public endpoint)."""
    job = jobs.get_job(job_id)
    if job is None:
        return None
    try:
        path, _ = _resolve_job_video(int(job_id), int(job["company_id"]))
    except SocialPublishingError:
        return None
    return path


def save_social_connection(
    *,
    company_id: int,
    platform: str,
    account_id: str,
    account_name: str,
    access_token: str,
    refresh_token: str | None = None,
    scopes: str = "",
    expires_at: str | None = None,
    refresh_expires_at: str | None = None,
) -> dict[str, Any]:
    if platform not in PLATFORM_CAPABILITIES:
        raise SocialPublishingError(f"Unsupported platform: {platform}")
    if not account_id.strip() or not access_token.strip():
        raise SocialAuthError("account_id and access_token are required.")

    now = _now_iso()
    acc_enc = encrypt_token(access_token.strip())
    ref_enc = encrypt_token(refresh_token.strip()) if refresh_token and refresh_token.strip() else None

    acct_id = account_id.strip()
    acct_name = account_name.strip()
    scope_str = scopes.strip()
    with db.session() as conn:
        cur = conn.execute(
            """
            UPDATE social_connections
            SET account_name = ?, access_token_enc = ?, refresh_token_enc = ?, scopes = ?,
                expires_at = ?, refresh_expires_at = ?, status = 'connected', status_message = NULL, updated_at = ?
            WHERE company_id = ? AND platform = ? AND account_id = ?
            """,
            (acct_name, acc_enc, ref_enc, scope_str, expires_at, refresh_expires_at, now, company_id, platform, acct_id),
        )
        if cur.rowcount == 0:
            conn.execute(
                """
                INSERT INTO social_connections (
                    company_id, platform, account_id, account_name,
                    access_token_enc, refresh_token_enc, scopes, expires_at, refresh_expires_at,
                    status, status_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'connected', NULL, ?, ?)
                """,
                (company_id, platform, acct_id, acct_name, acc_enc, ref_enc, scope_str, expires_at, refresh_expires_at, now, now),
            )
    return {
        "company_id": company_id,
        "platform": platform,
        "account_id": account_id.strip(),
        "account_name": account_name.strip(),
        "scopes": scopes.strip(),
        "connected": True,
    }


def _get_platform_credentials(company_id: int, platform: str) -> tuple[str, str] | None:
    """Return (account_id, usable access token) server-side; never expose to frontend.

    Expiring tokens (TikTok, X, LinkedIn with refresh tokens) are refreshed first. Raises SocialAuthError
    when the connection needs to be reconnected (it is flagged so the Accounts page says so)."""
    from video.social import oauth

    if platform == "linkedin_personal":
        li = db.get_linkedin(company_id)
        if li and li.get("access_token") and li.get("member_sub"):
            return str(li["member_sub"]), oauth.fresh_linkedin_token(company_id, li)
        return None

    with db.session() as conn:
        row = conn.execute(
            """
            SELECT * FROM social_connections
            WHERE company_id = ? AND platform = ?
            ORDER BY id DESC LIMIT 1
            """,
            (company_id, platform),
        ).fetchone()
    if row is None:
        return None
    enc = str(row["access_token_enc"])
    plaintext = decrypt_token(enc)
    if needs_reencryption(enc):
        with db.session() as conn:
            conn.execute(
                "UPDATE social_connections SET access_token_enc = ?, updated_at = ? WHERE id = ?",
                (encrypt_token(plaintext), _now_iso(), int(row["id"])),
            )
    return str(row["account_id"]), oauth.fresh_social_token(dict(row), plaintext)


def get_tiktok_creator_info(company_id: int) -> dict[str, Any]:
    """Fetch creator_info for the company's connected TikTok account (refreshing token if needed)."""
    from video.social import apps as social_apps
    from video.social.publishers import query_tiktok_creator_info

    creds = _get_platform_credentials(company_id, "tiktok")
    if creds is None:
        raise SocialAuthError("TikTok is not connected. Open Social Accounts and click Connect.")
    _, access_token = creds
    creator = query_tiktok_creator_info(access_token)
    cfg = social_apps.tiktok_settings()
    return {
        "ok": True,
        "creator": creator,
        "audited": bool(cfg["audited"]),
        "env": str(cfg["env"]),
    }


def list_company_platforms(company_id: int) -> list[dict[str, Any]]:
    from video.social import apps, oauth

    status_by_platform = {c["platform"]: c for c in oauth.account_cards(company_id)}
    with db.session() as conn:
        rows = conn.execute(
            "SELECT platform, account_id, account_name, scopes, expires_at FROM social_connections WHERE company_id = ?",
            (company_id,),
        ).fetchall()
    by_plat = {str(r["platform"]): dict(r) for r in rows}
    li_personal = db.get_linkedin(company_id)

    out: list[dict[str, Any]] = []
    for key, cap in PLATFORM_CAPABILITIES.items():
        if key == "linkedin_personal":
            connected = bool(li_personal and li_personal.get("access_token") and li_personal.get("member_sub"))
            account_name = (li_personal or {}).get("display_name") or ""
        else:
            rec = by_plat.get(key)
            connected = rec is not None
            account_name = (rec or {}).get("account_name") or ""
        app = apps.PLATFORM_APP.get(key)
        card = status_by_platform.get(key)
        status = card["status"] if card else ("connected" if connected else "not_connected")
        out.append(
            {
                **cap.to_dict(),
                # A connection that must be reconnected can't publish: report it as not connected.
                "connected": connected and status != "needs_reconnect",
                "status": status,
                "account_name": account_name,
                "app_configured": apps.is_configured(app) if app else False,
            }
        )
    return out


def _resolve_job_video(job_id: int, company_id: int) -> tuple[Path, dict[str, Any]]:
    job = jobs.get_job_for_company(job_id, company_id)
    if job is None:
        raise SocialPublishingError("Video job not found.", code="not_found")
    if job["status"] != jobs.STATUS_COMPLETED:
        raise SocialPublishingError("Video job must be COMPLETED before publishing.", code="not_ready")
    assets = jobs.list_job_assets(job_id, company_id)
    vstorage = storage.get_video_storage()
    # Prefer composed_video if available, otherwise fallback to original output video.
    for target_type in ("composed_video", "video"):
        for a in assets:
            if a["asset_type"] == target_type and a["status"] == storage.ASSET_READY:
                p = vstorage.resolve_existing(a["storage_key"])
                if p is not None:
                    return p, a
    raise SocialPublishingError("No ready MP4 video file found for this job.", code="missing_asset")


def _probe_for_job_video(video_path: Path, probe_fn: Callable[[Path], ProbeResult] | None = None) -> ProbeResult:
    if probe_fn is not None:
        return probe_fn(video_path)
    try:
        return probe_media_file(video_path, expect_audio=False)
    except Exception:
        # Fallback basic MP4 metadata if ffprobe binary is unavailable on host
        size, _ = storage.validate_video_file(video_path)
        return ProbeResult(
            duration_seconds=5.0,
            width=1280,
            height=720,
            fps=25.0,
            video_codec="h264",
            audio_codec=None,
            has_audio=False,
            size_bytes=size,
        )


def check_publish_compatibility(
    *,
    company_id: int,
    job_id: int,
    platforms: list[str],
    public_video_url: str | None = None,
    probe_fn: Callable[[Path], ProbeResult] | None = None,
) -> dict[str, Any]:
    video_path, asset = _resolve_job_video(job_id, company_id)
    probe = _probe_for_job_video(video_path, probe_fn=probe_fn)
    if not public_video_url:
        public_video_url = signed_public_video_url(job_id, company_id)
    reports = {
        plat: validate_video_for_platform(
            plat,
            probe,
            has_public_url=bool(public_video_url and public_video_url.startswith("https://")),
        ).to_dict()
        for plat in platforms
    }
    return {
        "job_id": job_id,
        "asset_type": asset["asset_type"],
        "probe": probe.to_dict(),
        "reports": reports,
    }


def list_job_publications(job_id: int, company_id: int) -> list[dict[str, Any]]:
    with db.session() as conn:
        rows = conn.execute(
            """
            SELECT id, job_id, platform, caption, status, platform_post_id,
                   platform_post_url, warnings_json, error_message, attempt_count,
                   created_at, updated_at, published_at
            FROM video_publications
            WHERE job_id = ? AND company_id = ?
            ORDER BY id DESC
            """,
            (job_id, company_id),
        ).fetchall()
    out: list[dict[str, Any]] = []
    for r in rows:
        d = dict(r)
        try:
            d["warnings"] = json.loads(d.pop("warnings_json") or "[]")
        except json.JSONDecodeError:
            d["warnings"] = []
        out.append(d)
    return out


def publish_video_to_platforms(
    *,
    company_id: int,
    job_id: int,
    platforms: list[str],
    caption: str,
    title: str = "",
    public_video_url: str | None = None,
    idempotency_key: str | None = None,
    platform_options: dict[str, Any] | None = None,
    publisher_factory: Callable[[str], Any] | None = None,
    probe_fn: Callable[[Path], ProbeResult] | None = None,
) -> list[dict[str, Any]]:
    """
    Publish a completed video to one or more platforms independently.
    Protects temporary video asset during upload and prevents duplicate publishing.
    """
    caption = format_post(caption)  # message, blank line, hashtags: on every platform
    video_path, asset = _resolve_job_video(job_id, company_id)
    probe = _probe_for_job_video(video_path, probe_fn=probe_fn)
    clean_idem = (idempotency_key or "").strip() or None
    factory = publisher_factory or get_publisher
    if not public_video_url and any(
        PLATFORM_CAPABILITIES.get(p) is not None and PLATFORM_CAPABILITIES[p].requires_public_video_url for p in platforms
    ):
        # Instagram fetches the MP4 itself: hand it a signed, expiring link served by this app.
        public_video_url = signed_public_video_url(job_id, company_id)

    # Protect the asset from the cleanup task during upload with a BOUNDED lock (previously pinned to
    # 2099: a crash mid-upload, or two overlapping publishes, left the file undeletable forever).
    original_expires = asset.get("expires_at")
    if isinstance(original_expires, str) and original_expires.startswith("2099"):
        original_expires = storage.compute_video_expiry_iso()
    lock_until = (datetime.now(timezone.utc) + timedelta(hours=3)).isoformat(timespec="seconds")
    with db.session() as conn:
        conn.execute(
            "UPDATE video_assets SET expires_at = ? WHERE id = ? AND (expires_at IS NULL OR expires_at < ?)",
            (lock_until, asset["id"], lock_until),
        )

    results: list[dict[str, Any]] = []
    try:
        for plat in platforms:
            now = _now_iso()
            with db.session() as conn:
                if clean_idem:
                    existing = conn.execute(
                        """
                        SELECT * FROM video_publications
                        WHERE company_id = ? AND job_id = ? AND platform = ? AND idempotency_key = ?
                        """,
                        (company_id, job_id, plat, clean_idem),
                    ).fetchone()
                    if existing is not None:
                        d = dict(existing)
                        d["duplicate_prevented"] = True
                        results.append(d)
                        continue

                # Block if already PUBLISHED, or if an upload for this job/platform is in flight right now
                # (double-click / two tabs would otherwise post the same video twice). An UPLOADING row
                # older than 15 minutes is treated as abandoned so a crashed upload can be retried.
                stale_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=15)).isoformat(timespec="seconds")
                # UNCONFIRMED = the platform may have published it (timeout after upload). Block re-posting
                # for an hour so a nervous retry can't create a duplicate; the user checks the platform first.
                unconfirmed_cutoff = (datetime.now(timezone.utc) - timedelta(minutes=60)).isoformat(timespec="seconds")
                already_pub = conn.execute(
                    """
                    SELECT * FROM video_publications
                    WHERE company_id = ? AND job_id = ? AND platform = ?
                      AND (status = 'PUBLISHED'
                           OR (status = 'UPLOADING' AND updated_at >= ?)
                           OR (status = 'UNCONFIRMED' AND updated_at >= ?))
                    ORDER BY CASE status WHEN 'PUBLISHED' THEN 0 ELSE 1 END
                    LIMIT 1
                    """,
                    (company_id, job_id, plat, stale_cutoff, unconfirmed_cutoff),
                ).fetchone()
                if already_pub is not None:
                    d = dict(already_pub)
                    d["duplicate_prevented"] = True
                    results.append(d)
                    continue

                cur = conn.execute(
                    """
                    INSERT INTO video_publications (
                        job_id, company_id, platform, idempotency_key, caption,
                        status, attempt_count, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, 'UPLOADING', 1, ?, ?)
                    """,
                    (job_id, company_id, plat, clean_idem, caption[:3000], now, now),
                )
                pub_id = int(cur.lastrowid)

            compat = validate_video_for_platform(
                plat,
                probe,
                has_public_url=bool(public_video_url and public_video_url.startswith("https://")),
            )
            if not compat.compatible:
                err = "; ".join(compat.errors)
                with db.session() as conn:
                    conn.execute(
                        """
                        UPDATE video_publications
                        SET status = 'FAILED', error_message = ?, warnings_json = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (err, json.dumps(list(compat.warnings)), _now_iso(), pub_id),
                    )
                results.append(
                    {
                        "id": pub_id,
                        "platform": plat,
                        "status": "FAILED",
                        "error_message": err,
                        "warnings": list(compat.warnings),
                    }
                )
                continue

            from video.social.x_router import publish_x_via_router, select_x_engine

            # Browser automation for X is switched off: X's rules forbid scripting its website and can suspend
            # the account. Posts go through the official API only.
            if plat == "twitter_x" and os.getenv("X_BROWSER_AUTOMATION", "").strip() == "allow-at-own-risk" \
                    and select_x_engine(company_id) == "selenium":
                r = publish_x_via_router(
                    company_id=company_id,
                    user_id=0,
                    caption=caption,
                    video_path=video_path,
                    requested_engine="selenium",
                    idempotency_key=clean_idem,
                )
                if r.get("ok"):
                    with db.session() as conn:
                        conn.execute(
                            """
                            UPDATE video_publications
                            SET status = 'PUBLISHED', platform_post_id = ?, platform_post_url = ?,
                                published_at = ?, updated_at = ?
                            WHERE id = ?
                            """,
                            (r.get("platform_post_id"), r.get("platform_post_url"), _now_iso(), _now_iso(), pub_id),
                        )
                    from video_engine.brand_learning import forget as _forget_style

                    _forget_style(company_id)
                    results.append(
                        {
                            "id": pub_id,
                            "platform": plat,
                            "engine": "selenium",
                            "status": "PUBLISHED",
                            "platform_post_id": r.get("platform_post_id"),
                            "platform_post_url": r.get("platform_post_url"),
                        }
                    )
                else:
                    with db.session() as conn:
                        conn.execute(
                            "UPDATE video_publications SET status = 'FAILED', error_message = ?, updated_at = ? WHERE id = ?",
                            (r.get("error_message"), _now_iso(), pub_id),
                        )
                    results.append(
                        {
                            "id": pub_id,
                            "platform": plat,
                            "engine": "selenium",
                            "status": "FAILED",
                            "error_message": r.get("error_message"),
                        }
                    )
                continue

            cap = PLATFORM_CAPABILITIES[plat]
            creds_error = ""
            try:
                creds = (
                    _get_platform_credentials(company_id, plat) if cap.headless_api_available else ("manual", "manual")
                )
            except ValueError:
                # Token can't be decrypted (encryption key changed): fail this platform cleanly instead of
                # leaving the row stuck in UPLOADING and skipping the remaining platforms.
                creds = None
                creds_error = f"{cap.display_name} connection is no longer valid. Please reconnect the account."
            except SocialAuthError as exc:
                # Expired and could not be refreshed (connection is flagged "needs reconnect").
                creds = None
                creds_error = str(exc)
            if cap.headless_api_available and creds is None:
                err = creds_error or f"{cap.display_name} is not connected for this company."
                with db.session() as conn:
                    conn.execute(
                        """
                        UPDATE video_publications
                        SET status = 'FAILED', error_message = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (err, _now_iso(), pub_id),
                    )
                results.append({"id": pub_id, "platform": plat, "status": "FAILED", "error_message": err})
                continue

            assert creds is not None
            account_id, access_token = creds
            try:
                pub_res: SocialPublishResult = factory(plat).publish_video(
                    SocialPublishRequest(
                        platform=plat,
                        account_id=account_id,
                        account_name=_account_name_for(company_id, plat),
                        access_token=access_token,
                        video_path=video_path,
                        caption=caption,
                        title=title,
                        public_video_url=public_video_url,
                        extra=dict((platform_options or {}).get(plat) or {}),
                    )
                )
                all_warnings = list(compat.warnings) + list(pub_res.warnings)
                pub_ts = _now_iso() if pub_res.status == "PUBLISHED" else None
                with db.session() as conn:
                    conn.execute(
                        """
                        UPDATE video_publications
                        SET status = ?, platform_post_id = ?, platform_post_url = ?,
                            warnings_json = ?, error_message = ?, updated_at = ?, published_at = ?
                        WHERE id = ?
                        """,
                        (
                            pub_res.status,
                            pub_res.platform_post_id,
                            pub_res.platform_post_url,
                            json.dumps(all_warnings),
                            pub_res.manual_instructions or None,
                            _now_iso(),
                            pub_ts,
                            pub_id,
                        ),
                    )
                results.append(
                    {
                        "id": pub_id,
                        "platform": plat,
                        "status": pub_res.status,
                        "platform_post_id": pub_res.platform_post_id,
                        "platform_post_url": pub_res.platform_post_url,
                        "warnings": all_warnings,
                        "manual_instructions": pub_res.manual_instructions,
                    }
                )
            except SocialPublishingError as exc:
                final_status = "UNCONFIRMED" if exc.code == "unconfirmed" else "FAILED"
                if isinstance(exc, SocialAuthError):
                    # The platform says the token is no longer valid (e.g. Meta error 190, 401, or 403).
                    from video.social.oauth import mark_platform_needs_reconnect

                    mark_platform_needs_reconnect(company_id, plat, str(exc))
                with db.session() as conn:
                    conn.execute(
                        """
                        UPDATE video_publications
                        SET status = ?, error_message = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (final_status, str(exc), _now_iso(), pub_id),
                    )
                results.append(
                    {
                        "id": pub_id,
                        "platform": plat,
                        "status": final_status,
                        "error_message": str(exc),
                        "retryable": exc.retryable,
                    }
                )
            except (httpx.TimeoutException, httpx.RemoteProtocolError, httpx.ReadError) as exc:
                # Connection dropped mid-request: the platform may have completed it. Don't invite a retry.
                logger.warning("Social publish outcome unknown (%s): %s", plat, exc)
                msg = (
                    f"{plat}: the connection dropped before the platform confirmed. The video may already be "
                    "posted; check the account before trying again (re-posting is blocked for 60 minutes)."
                )
                with db.session() as conn:
                    conn.execute(
                        "UPDATE video_publications SET status = 'UNCONFIRMED', error_message = ?, updated_at = ? WHERE id = ?",
                        (msg, _now_iso(), pub_id),
                    )
                results.append({"id": pub_id, "platform": plat, "status": "UNCONFIRMED", "error_message": msg})
            except Exception as exc:  # noqa: BLE001
                logger.exception("Unexpected social publish error (%s): %s", plat, exc)
                with db.session() as conn:
                    conn.execute(
                        """
                        UPDATE video_publications
                        SET status = 'FAILED', error_message = ?, updated_at = ?
                        WHERE id = ?
                        """,
                        (f"Publishing failed: {exc}", _now_iso(), pub_id),
                    )
                results.append(
                    {"id": pub_id, "platform": plat, "status": "FAILED", "error_message": f"Publishing failed: {exc}"}
                )
    finally:
        # Restore only if no overlapping publish extended the lock further, and never shorter than
        # 15 minutes from now (Instagram may still be downloading from the signed link).
        floor = (datetime.now(timezone.utc) + timedelta(minutes=15)).isoformat(timespec="seconds")
        restore_to = max(str(original_expires or ""), floor)
        with db.session() as conn:
            conn.execute(
                "UPDATE video_assets SET expires_at = ? WHERE id = ? AND expires_at = ?",
                (restore_to, asset["id"], lock_until),
            )

    for res in results:
        _record_publication_safe(
            company_id,
            platform=str(res.get("platform") or ""),
            status=str(res.get("status") or "FAILED").lower(),
            video_job_id=job_id,
            external_post_id=res.get("platform_post_id"),
            external_url=res.get("platform_post_url"),
            error_message=res.get("message") if str(res.get("status") or "").upper() != "PUBLISHED" else None,
        )

    return results


def _record_publication_safe(
    company_id: int,
    *,
    platform: str,
    status: str,
    video_job_id: int | None = None,
    draft_id: int | None = None,
    caption: str = "",
    external_post_id: str | None = None,
    external_url: str | None = None,
    error_message: str | None = None,
) -> None:
    try:
        ci = db.find_content_item_by_ref(company_id, video_job_id=video_job_id, draft_id=draft_id)
        if not ci:
            ci_id = db.create_content_item(
                company_id,
                kind="video" if video_job_id else "image",
                title=(caption or f"Post ({platform})")[:500],
                caption=caption,
                settings_json=json.dumps(
                    {k: v for k, v in (("video_job_id", video_job_id), ("draft_id", draft_id)) if v is not None}
                )
                or None,
                status="published" if status == "published" else "failed",
            )
        else:
            ci_id = int(ci["id"])
            if status == "published":
                db.update_content_item(ci_id, company_id, status="published")
        pub_at = _now_iso() if status == "published" else None
        db.record_publication(
            company_id,
            ci_id,
            platform=platform,
            status=status,
            external_post_id=external_post_id,
            external_url=external_url,
            error_message=error_message,
            published_at=pub_at,
        )
    except Exception:
        logger.debug("Could not record publication row for %s", platform, exc_info=True)


def publish_post_to_meta(
    *,
    company_id: int,
    platform: str,
    caption: str = "",
    image_bytes: bytes | None = None,
    public_image_url: str | None = None,
) -> dict[str, Any]:
    """Publish a text or image post to Facebook Page or Instagram via Meta Graph API.

    Marks the connection as ``needs_reconnect`` if Meta rejects the token (e.g. error code 190).
    """
    caption = format_post(caption)  # message, blank line, hashtags: on every platform
    from video.social.publishers import FacebookPageVideoPublisher, InstagramReelsPublisher

    if platform not in ("facebook_page", "instagram_reels"):
        raise SocialPublishingError(f"Unsupported Meta post platform: {platform}")
    creds = _get_platform_credentials(company_id, platform)
    if creds is None:
        raise SocialAuthError(f"{platform} is not connected for this company.")
    account_id, access_token = creds
    try:
        if platform == "facebook_page":
            pub = FacebookPageVideoPublisher()
            if image_bytes or public_image_url:
                res = pub.publish_image(
                    account_id,
                    access_token,
                    image_url=public_image_url,
                    image_bytes=image_bytes,
                    caption=caption,
                )
            else:
                res = pub.publish_text(account_id, access_token, caption)
        else:
            pub_ig = InstagramReelsPublisher()
            if not public_image_url:
                raise SocialPublishingError(
                    "Instagram requires a publicly accessible HTTPS image URL (set PUBLIC_BASE_URL)."
                )
            res = pub_ig.publish_image(
                account_id,
                access_token,
                image_url=public_image_url,
                caption=caption,
            )
    except SocialAuthError as exc:
        from video.social.oauth import mark_platform_needs_reconnect

        mark_platform_needs_reconnect(company_id, platform, str(exc))
        raise
    return {
        "ok": True,
        "platform": platform,
        "status": res.status,
        "platform_post_id": res.platform_post_id,
        "platform_post_url": res.platform_post_url,
    }


def _account_name_for(company_id: int, platform: str) -> str:
    with db.session() as conn:
        row = conn.execute(
            "SELECT account_name FROM social_connections WHERE company_id = ? AND platform = ?",
            (int(company_id), platform),
        ).fetchone()
    return str(row["account_name"] or "") if row else ""


def publish_post_to_x(
    *,
    company_id: int,
    caption: str = "",
    image_bytes: bytes | None = None,
) -> dict[str, Any]:
    """Publish a text or image post to X (Twitter) via API v2, logging usage and mapping 401/402/429."""
    caption = format_post(caption)  # message, blank line, hashtags: on every platform
    from video.social.publishers import TwitterXVideoPublisher

    creds = _get_platform_credentials(company_id, "twitter_x")
    if creds is None:
        raise SocialAuthError("X (Twitter) is not connected for this company.")
    _account_id, access_token = creds
    username = _account_name_for(company_id, "twitter_x")
    pub = TwitterXVideoPublisher()
    call_type = "x_image_post" if image_bytes else "x_text_post"
    try:
        if image_bytes:
            res = pub.publish_image(access_token, image_bytes=image_bytes, text=caption, username=username)
        else:
            res = pub.publish_text(access_token, caption, username=username)
    except SocialAuthError as exc:
        from video.social.oauth import mark_platform_needs_reconnect

        mark_platform_needs_reconnect(company_id, "twitter_x", str(exc))
        raise
    logger.info("X API call completed company_id=%s type=%s tweet_id=%s", company_id, call_type, res.platform_post_id)
    return {
        "ok": True,
        "platform": "twitter_x",
        "status": res.status,
        "platform_post_id": res.platform_post_id,
        "platform_post_url": res.platform_post_url,
    }


def publish_post_to_tiktok(*, company_id: int, caption: str = "", public_image_url: str | None = None) -> dict[str, Any]:
    """Publish a photo post to TikTok (the photo is pulled from a public, verified HTTPS link)."""
    caption = format_post(caption)  # message, blank line, hashtags: on every platform
    from video.social.publishers import TikTokVideoPublisher

    creds = _get_platform_credentials(company_id, "tiktok")
    if creds is None:
        raise SocialAuthError("TikTok is not connected for this company.")
    _account_id, access_token = creds
    if not public_image_url:
        raise SocialPublishingError("TikTok photo posts need a public image link (set PUBLIC_MEDIA_BASE_URL).",
                                    code="public_url_required")
    try:
        res = TikTokVideoPublisher().publish_photo(access_token, image_url=public_image_url, caption=caption)
    except SocialAuthError as exc:
        from video.social.oauth import mark_platform_needs_reconnect

        mark_platform_needs_reconnect(company_id, "tiktok", str(exc))
        raise
    return {"ok": True, "platform": "tiktok", "status": res.status, "platform_post_id": res.platform_post_id,
            "platform_post_url": res.platform_post_url, "warnings": list(res.warnings)}


def _normalize_social_platform(name: str) -> str:
    n = (name or "").strip().lower()
    return {
        "facebook": "facebook_page",
        "facebook_page": "facebook_page",
        "instagram": "instagram_reels",
        "instagram_reels": "instagram_reels",
        "x": "twitter_x",
        "twitter": "twitter_x",
        "twitter_x": "twitter_x",
        "tiktok": "tiktok",
    }.get(n, n)


def publish_post_to_platforms(
    *,
    company_id: int,
    platforms: list[str],
    caption: str = "",
    image_bytes: bytes | None = None,
    public_image_url: str | None = None,
    draft_id: int | None = None,
) -> dict[str, Any]:
    """Publish a post to one or more platforms independently so one failure does not block others."""
    caption = format_post(caption)  # message, blank line, hashtags: on every platform
    results: list[dict[str, Any]] = []
    seen: set[str] = set()
    for raw_plat in platforms:
        plat = _normalize_social_platform(raw_plat)
        if not plat or plat in seen:
            continue
        seen.add(plat)
        try:
            if plat in ("facebook_page", "instagram_reels"):
                res = publish_post_to_meta(
                    company_id=company_id,
                    platform=plat,
                    caption=caption,
                    image_bytes=image_bytes,
                    public_image_url=public_image_url,
                )
            elif plat == "twitter_x":
                res = publish_post_to_x(
                    company_id=company_id,
                    caption=caption,
                    image_bytes=image_bytes,
                )
            elif plat == "tiktok":
                res = publish_post_to_tiktok(company_id=company_id, caption=caption, public_image_url=public_image_url)
            else:
                res = {"ok": False, "platform": plat, "status": "FAILED", "message": f"Unsupported platform: {plat}"}
            results.append(res)
        except SocialAuthError as exc:
            _record_publication_safe(company_id, platform=plat, status="failed", caption=caption, error_message=str(exc), draft_id=draft_id)
            results.append(
                {"ok": False, "platform": plat, "status": "FAILED", "needs_reconnect": True, "message": str(exc)}
            )
        except SocialPublishingError as exc:
            _record_publication_safe(company_id, platform=plat, status="failed", caption=caption, error_message=str(exc), draft_id=draft_id)
            results.append(
                {
                    "ok": False,
                    "platform": plat,
                    "status": "FAILED",
                    "code": exc.code,
                    "retryable": exc.retryable,
                    "message": str(exc),
                }
            )
        except Exception as exc:  # noqa: BLE001
            _record_publication_safe(company_id, platform=plat, status="failed", caption=caption, error_message=str(exc), draft_id=draft_id)
            results.append({"ok": False, "platform": plat, "status": "FAILED", "message": str(exc)})
    for r in results:
        if r.get("ok"):
            _record_publication_safe(
                company_id,
                platform=str(r.get("platform") or ""),
                status="published",
                caption=caption,
                draft_id=draft_id,
                external_post_id=r.get("platform_post_id"),
                external_url=r.get("platform_post_url"),
            )
    return {"ok": any(r.get("ok") for r in results), "results": results}
