from __future__ import annotations

import json
import logging
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

# Media files only (logos, brand assets). Every record lives in SQL Server.
DATA_DIR = Path(__file__).resolve().parent / ".data"


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


_mssql_engines: dict[str, Any] = {}


def is_mssql() -> bool:
    from db_engine import is_mssql_url, resolve_database_url

    return is_mssql_url(resolve_database_url())


def _get_mssql_engine():
    from db_engine import create_postroom_engine, resolve_database_url

    url = resolve_database_url()
    eng = _mssql_engines.get(url)
    if eng is None:
        eng = create_postroom_engine(url)
        _mssql_engines[url] = eng
    return eng


class DatabaseNotConfigured(RuntimeError):
    """Raised when POSTROOM_DB_URL does not point at SQL Server."""


def connect() -> Any:
    """Open a connection to the Postroom SQL Server database (PostroomDB).

    All application data lives in SQL Server. Set POSTROOM_DB_URL (mssql+pyodbc) or POSTROOM_MSSQL_ODBC
    in .env; the schema is created and upgraded by Alembic (`alembic upgrade head`, run automatically on start).
    """
    if not is_mssql():
        raise DatabaseNotConfigured(
            "Postroom stores all data in SQL Server. Set POSTROOM_DB_URL in .env, e.g. "
            "mssql+pyodbc:///?odbc_connect=DRIVER%3D%7BODBC+Driver+17+for+SQL+Server%7D%3BSERVER%3Dlocalhost%3B"
            "DATABASE%3DPostroomDB%3BTrusted_Connection%3Dyes%3BTrustServerCertificate%3Dyes"
        )
    from db_engine import MssqlCompatConnection

    return MssqlCompatConnection(_get_mssql_engine())


@contextmanager
def session() -> Iterator[Any]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    """Fail fast at startup if SQL Server is not configured or not reachable."""
    with session() as conn:
        conn.execute("SELECT 1").fetchone()


def _company_from_row(row: Any, *, include_secret: bool = False) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    if not include_secret:
        data.pop("password_hash", None)
    site = str(data.get("website") or "")
    if "@" in site:  # an email saved as the website ("https://name@domain") is never spoken or shown as a link
        host = site.split("://")[-1].split("@")[-1].strip("/ ")
        data["website"] = f"https://{host}" if "." in host and " " not in host else ""
    return data


def create_company(
    *,
    email: str,
    password_hash: str,
    company_name: str,
    what_they_do: str = "",
    audience: str = "",
    offer: str = "",
    proof: str = "",
    voice: str = "",
    brand_colors: str = "",
    website: str = "",
    username: str | None = None,
    contact_number: str = "",
    account_type: str = "company",
    otp_verified: bool = True,
    approval_status: str = "approved",
    free_generation_enabled: bool = True,
    created_by_admin_id: int | None = None,
    is_admin: bool = False,
) -> dict[str, Any]:
    now = _now()
    uname = (username or "").strip().lower() or None
    acct_type = (account_type or "company").strip().lower()
    if acct_type not in ("individual", "company"):
        acct_type = "company"
    with session() as conn:
        cur = conn.execute(
            """
            INSERT INTO companies (
                email, username, contact_number, account_type, password_hash, company_name,
                what_they_do, audience, offer, proof, voice, brand_colors, website, created_at,
                is_admin, otp_verified, otp_verified_at, approval_status, approved_at,
                suspension_reason, free_generation_enabled, created_by_admin_id
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, '', ?, ?)
            """,
            (
                email,
                uname,
                (contact_number or "").strip(),
                acct_type,
                password_hash,
                company_name,
                what_they_do,
                audience,
                offer,
                proof,
                voice,
                brand_colors,
                website,
                now,
                1 if is_admin else 0,
                1 if otp_verified else 0,
                now if otp_verified else None,
                approval_status,
                now if approval_status == "approved" else None,
                1 if free_generation_enabled else 0,
                created_by_admin_id,
            ),
        )
        company_id = int(cur.lastrowid)
    company = get_company(company_id)
    if company is None:
        raise RuntimeError("Company was not saved")
    return company


def get_company(company_id: int) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute("SELECT * FROM companies WHERE id = ?", (company_id,)).fetchone()
    company = _company_from_row(row)
    line = active_business_line()
    return focus_company(company, line) if company and line else company


# ---- Business lines: one company, several lines of business (finance advisory, zakat, tax...). ----------------
# A post, plan or video made for one line only talks about that line: get_company() returns the company narrowed to
# it while a generation request (X-Business-Line header) or a video job of that line is being worked on.
import contextvars as _cv
import re as _re
import threading as _th

ACTIVE_LINE: _cv.ContextVar[str | None] = _cv.ContextVar("active_business_line", default=None)
JOB_LINE: dict[int, str] = {}        # video job id -> business line id (set by the worker)
THREAD_JOB: dict[int, int] = {}      # worker thread ident -> job id
_JOB_THREAD = _re.compile(r"^(?:scenes|reel|voice|avatar-prep)-(\d+)")


def active_business_line() -> str | None:
    line = ACTIVE_LINE.get()
    if line:
        return line
    if not JOB_LINE:
        return None
    th = _th.current_thread()
    m = _JOB_THREAD.match(th.name or "")
    job_id = int(m.group(1)) if m else THREAD_JOB.get(th.ident or 0)
    return JOB_LINE.get(job_id) if job_id else None


def business_lines(company: dict[str, Any] | None) -> list[dict[str, str]]:
    try:
        raw = json.loads((company or {}).get("profile_extra_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        raw = {}
    out = []
    for item in (raw.get("business_lines") if isinstance(raw, dict) else None) or []:
        if isinstance(item, dict) and str(item.get("name") or "").strip():
            out.append({k: str(item.get(k) or "").strip() for k in
                        ("id", "name", "description", "services", "audience", "keywords")})
    return out


def focus_company(company: dict[str, Any], line_id: str) -> dict[str, Any]:
    """The company narrowed to one business line: its description, services and audience, and only the offers
    saved for that line (or for every line)."""
    line = next((ln for ln in business_lines(company) if ln["id"] == line_id), None)
    if not line:
        return company
    out = dict(company)
    name = company.get("company_name") or "The company"
    out["what_they_do"] = (f"{name}, {line['name']} line: {line['description']}".strip()
                           if line["description"] else f"{name}, {line['name']}")
    if line["services"]:
        out["offer"] = line["services"]
    if line["audience"]:
        out["audience"] = line["audience"]
    out["business_line"] = line
    out["business_line_rule"] = (
        f"This content is ONLY about the '{line['name']}' line of business"
        + (f" ({line['keywords']})" if line["keywords"] else "")
        + ". Do not mention or promote the company's other lines of business.")
    try:
        offers = json.loads(company.get("offers_json") or "[]")
        out["offers_json"] = json.dumps([o for o in offers if isinstance(o, dict)
                                         and str(o.get("line") or "") in ("", line_id)], ensure_ascii=False)
    except (json.JSONDecodeError, TypeError):
        pass
    return out


def get_company_by_email(email: str) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute("SELECT * FROM companies WHERE email = ?", (email,)).fetchone()
    return _company_from_row(row, include_secret=True)


def count_companies() -> int:
    with session() as conn:
        row = conn.execute("SELECT COUNT(*) AS total FROM companies").fetchone()
    return int(row["total"]) if row else 0


def update_company(
    company_id: int,
    *,
    company_name: str,
    what_they_do: str,
    audience: str,
    offer: str,
    proof: str,
    voice: str,
    brand_colors: str,
    website: str,
) -> None:
    with session() as conn:
        conn.execute(
            """
            UPDATE companies
            SET company_name = ?, what_they_do = ?, audience = ?, offer = ?,
                proof = ?, voice = ?, brand_colors = ?, website = ?
            WHERE id = ?
            """,
            (
                company_name,
                what_they_do,
                audience,
                offer,
                proof,
                voice,
                brand_colors,
                website,
                company_id,
            ),
        )


def is_admin(company_id: int | None) -> bool:
    if not company_id:
        return False
    with session() as conn:
        row = conn.execute("SELECT is_admin, is_super_admin FROM companies WHERE id = ?", (int(company_id),)).fetchone()
    return bool(row and (row["is_admin"] or row["is_super_admin"]))


def is_super_admin(company_id: int | None) -> bool:
    if not company_id:
        return False
    with session() as conn:
        row = conn.execute("SELECT is_super_admin FROM companies WHERE id = ?", (int(company_id),)).fetchone()
    return bool(row and row["is_super_admin"])


def set_company_admin_role(company_id: int, *, is_admin_flag: bool) -> dict[str, Any] | None:
    with session() as conn:
        conn.execute(
            "UPDATE companies SET is_admin = ? WHERE id = ?",
            (1 if is_admin_flag else 0, int(company_id)),
        )
    return get_company(int(company_id))


def update_company_password(company_id: int, password_hash: str) -> None:
    with session() as conn:
        conn.execute(
            "UPDATE companies SET password_hash = ? WHERE id = ?",
            (password_hash, company_id),
        )


def create_password_reset_token(token: str, company_id: int, expires_at: str) -> None:
    with session() as conn:
        conn.execute(
            "INSERT INTO password_reset_tokens (token, company_id, expires_at, used, created_at) VALUES (?, ?, ?, 0, ?)",
            (token, company_id, expires_at, _now()),
        )


def get_password_reset_token(token: str) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM password_reset_tokens WHERE token = ?",
            (token,),
        ).fetchone()
    return dict(row) if row else None


def mark_password_reset_used(token: str) -> None:
    with session() as conn:
        conn.execute(
            "UPDATE password_reset_tokens SET used = 1 WHERE token = ?",
            (token,),
        )


def save_oauth_state(
    state: str,
    company_id: int,
    *,
    platform: str = "linkedin",
    code_verifier: str | None = None,
    return_to: str | None = None,
) -> None:
    with session() as conn:
        conn.execute(
            """
            INSERT INTO oauth_states (state, company_id, created_at, platform, code_verifier_enc, return_to)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                state,
                company_id,
                _now(),
                platform,
                _encrypt_secret(code_verifier) if code_verifier else None,
                return_to,
            ),
        )


OAUTH_STATE_TTL_SECONDS = 600


def pop_oauth_state_record(state: str, *, max_age_seconds: int = OAUTH_STATE_TTL_SECONDS) -> dict[str, Any] | None:
    """Consume an OAuth state; returns company_id, platform, code_verifier (decrypted) and return_to,
    or None when the state is unknown, already used, or older than max_age_seconds."""
    from datetime import datetime, timezone

    with session() as conn:
        row = conn.execute(
            "SELECT company_id, created_at, platform, code_verifier_enc, return_to FROM oauth_states WHERE state = ?",
            (state,),
        ).fetchone()
        cur = conn.execute("DELETE FROM oauth_states WHERE state = ?", (state,))
        # Opportunistic purge so the table cannot grow without bound.
        try:
            conn.execute(
                "DELETE FROM oauth_states WHERE created_at < datetime('now', ?)",
                (f"-{int(max_age_seconds)} seconds",),
            )
        except Exception:  # noqa: BLE001
            pass
    if row is None or cur.rowcount != 1:
        return None
    try:
        created = datetime.fromisoformat(str(row["created_at"]).replace("Z", "+00:00"))
        if created.tzinfo is None:
            created = created.replace(tzinfo=timezone.utc)
        if (datetime.now(timezone.utc) - created).total_seconds() > max_age_seconds:
            return None
    except (TypeError, ValueError):
        return None
    verifier_enc = str(row["code_verifier_enc"] or "")
    return {
        "company_id": int(row["company_id"]),
        "platform": str(row["platform"] or "linkedin"),
        "code_verifier": _decrypt_secret(verifier_enc) if verifier_enc else "",
        "return_to": str(row["return_to"] or ""),
    }


PUBLISH_UNCONFIRMED = "PUBLISH_UNCONFIRMED"


def claim_draft_for_publish(draft_id: int, company_id: int) -> bool:
    """Atomically mark a draft PUBLISHING. Returns False if it is already published or in flight,
    which prevents double posts from double-clicks, resubmits, or concurrent requests.
    Expired/deleted images can't be claimed (the cleanup task may be deleting them right now)."""
    with session() as conn:
        cur = conn.execute(
            """
            UPDATE drafts SET image_status = 'PUBLISHING'
            WHERE id = ? AND company_id = ?
              AND COALESCE(linkedin_post_id, '') = ''
              AND COALESCE(image_status, '') NOT IN ('PUBLISHING', 'EXPIRED', 'DELETED', 'PUBLISH_UNCONFIRMED')
            """,
            (draft_id, company_id),
        )
    return cur.rowcount == 1


def recover_stuck_publishing() -> int:
    """A crash/restart during a LinkedIn publish leaves the draft PUBLISHING forever. We don't know if the
    post went out, so flag it PUBLISH_UNCONFIRMED: the user is asked to check LinkedIn before re-posting."""
    with session() as conn:
        cur = conn.execute(
            "UPDATE drafts SET image_status = ? WHERE image_status = 'PUBLISHING' AND COALESCE(linkedin_post_id, '') = ''",
            (PUBLISH_UNCONFIRMED,),
        )
    return int(cur.rowcount or 0)


def acknowledge_unconfirmed_publish(draft_id: int, company_id: int) -> bool:
    """User has seen the 'check LinkedIn first' warning: allow exactly one more publish attempt."""
    with session() as conn:
        cur = conn.execute(
            "UPDATE drafts SET image_status = 'UPLOADED' WHERE id = ? AND company_id = ? AND image_status = ?",
            (draft_id, company_id, PUBLISH_UNCONFIRMED),
        )
    return cur.rowcount == 1


def _encrypt_secret(value: str) -> str:
    from video.social.crypto import encrypt_token

    return encrypt_token(value)


def _decrypt_secret(value: str) -> str:
    """Decrypt a stored token. Legacy plaintext rows (pre-encryption) are returned as-is."""
    if not value:
        return ""
    if not (value.startswith("v2:") or value.startswith("v1:")):
        return value
    from video.social.crypto import decrypt_token

    try:
        return decrypt_token(value)
    except ValueError:
        # Key rotated / SESSION_SECRET changed: treat as disconnected so the UI asks to reconnect.
        return ""


def save_linkedin(
    company_id: int,
    *,
    access_token: str,
    member_sub: str | None,
    display_name: str | None,
    email: str | None,
    refresh_token: str | None = None,
    expires_at: str | None = None,
    refresh_expires_at: str | None = None,
    scopes: str | None = None,
) -> None:
    enc_access = _encrypt_secret(access_token)
    enc_refresh = _encrypt_secret(refresh_token) if refresh_token else None
    with session() as conn:
        cur = conn.execute(
            """
            UPDATE linkedin_connections
            SET access_token = ?,
                member_sub = ?,
                display_name = ?,
                email = ?,
                refresh_token = ?,
                expires_at = ?,
                refresh_expires_at = ?,
                scopes = ?,
                status = 'connected',
                status_message = NULL
            WHERE company_id = ?
            """,
            (
                enc_access,
                member_sub,
                display_name,
                email,
                enc_refresh,
                expires_at,
                refresh_expires_at,
                scopes,
                company_id,
            ),
        )
        if cur.rowcount == 0:
            conn.execute(
                """
                INSERT INTO linkedin_connections (
                    company_id, access_token, member_sub, display_name, email,
                    refresh_token, expires_at, refresh_expires_at, scopes, status, status_message
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'connected', NULL)
                """,
                (
                    company_id,
                    enc_access,
                    member_sub,
                    display_name,
                    email,
                    enc_refresh,
                    expires_at,
                    refresh_expires_at,
                    scopes,
                ),
            )


def update_linkedin_tokens(
    company_id: int,
    *,
    access_token: str,
    refresh_token: str | None,
    expires_at: str | None,
    refresh_expires_at: str | None = None,
) -> None:
    """Store a refreshed LinkedIn token pair (keeps the old refresh token if none was returned)."""
    with session() as conn:
        conn.execute(
            """
            UPDATE linkedin_connections
            SET access_token = ?, refresh_token = COALESCE(?, refresh_token), expires_at = ?,
                refresh_expires_at = COALESCE(?, refresh_expires_at), status = 'connected', status_message = NULL
            WHERE company_id = ?
            """,
            (
                _encrypt_secret(access_token),
                _encrypt_secret(refresh_token) if refresh_token else None,
                expires_at,
                refresh_expires_at,
                company_id,
            ),
        )


def mark_linkedin_needs_reconnect(company_id: int, message: str) -> None:
    with session() as conn:
        conn.execute(
            "UPDATE linkedin_connections SET status = 'needs_reconnect', status_message = ? WHERE company_id = ?",
            (message[:500], company_id),
        )


def get_linkedin(company_id: int) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM linkedin_connections WHERE company_id = ?",
            (company_id,),
        ).fetchone()
    if not row:
        return None
    data = dict(row)
    stored = str(data.get("access_token") or "")
    data["access_token"] = _decrypt_secret(stored)
    data["refresh_token"] = _decrypt_secret(str(data.get("refresh_token") or ""))
    if stored and data["access_token"] and not stored.startswith("v2:"):
        # One-time migration of legacy plaintext / v1 rows to v2 ciphertext.
        try:
            with session() as conn:
                conn.execute(
                    "UPDATE linkedin_connections SET access_token = ? WHERE company_id = ? AND access_token = ?",
                    (_encrypt_secret(data["access_token"]), company_id, stored),
                )
        except Exception:  # noqa: BLE001
            pass
    return data


def clear_linkedin(company_id: int) -> None:
    with session() as conn:
        conn.execute("DELETE FROM linkedin_connections WHERE company_id = ?", (company_id,))


def latest_draft(company_id: int) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute(
            """
            SELECT * FROM drafts
            WHERE company_id = ?
            ORDER BY id DESC
            LIMIT 1
            """,
            (company_id,),
        ).fetchone()
    return _draft_from_row(row)


def list_drafts(
    company_id: int,
    limit: int = 25,
    *,
    created_by: int | None = None,
    since_iso: str | None = None,
    include_deleted: bool = False,
) -> list[dict[str, Any]]:
    where = ["company_id = ?"]
    if not include_deleted:
        where.append("deleted_at IS NULL")
    params: list[Any] = [company_id]
    if created_by is not None:
        where.append("created_by = ?")
        params.append(int(created_by))
    if since_iso:
        where.append("created_at >= ?")
        params.append(str(since_iso))
    params.append(max(1, min(100, int(limit))))
    with session() as conn:
        rows = conn.execute(
            f"""
            SELECT * FROM drafts
            WHERE {' AND '.join(where)}
            ORDER BY id DESC
            LIMIT ?
            """,
            params,
        ).fetchall()
    return [d for r in rows if (d := _draft_from_row(r)) is not None]


def get_draft(
    draft_id: int,
    company_id: int,
    *,
    created_by: int | None = None,
    include_deleted: bool = False,
) -> dict[str, Any] | None:
    sql = "SELECT * FROM drafts WHERE id = ? AND company_id = ?"
    if not include_deleted:
        sql += " AND deleted_at IS NULL"
    params: list[Any] = [draft_id, company_id]
    if created_by is not None:
        sql += " AND created_by = ?"
        params.append(int(created_by))
    with session() as conn:
        row = conn.execute(sql, params).fetchone()
    if row is None and created_by is None:
        from services.separation import note_miss

        note_miss("draft", draft_id, company_id)
    return _draft_from_row(row)


def delete_draft(draft_id: int, company_id: int) -> bool:
    """Soft-delete a draft for the user while keeping it visible to Super Admin."""
    with session() as conn:
        cur = conn.execute(
            "UPDATE drafts SET deleted_at = ?, image_status = 'DELETED' WHERE id = ? AND company_id = ? AND deleted_at IS NULL",
            (_now(), draft_id, company_id),
        )
    return cur.rowcount == 1


def create_draft(
    *,
    company_id: int,
    created_by: int | None = None,
    angle: str,
    provider: str,
    model: str,
    captions: list[str],
    caption: str,
    alt_text: str,
    image_prompt: str = "",
    image_format: str = "square",
    visual_style: str = "corporate_photography",
    platform: str | None = None,
    content_language: str | None = None,
    brief: str | None = None,
    facts: list[str] | None = None,
) -> dict[str, Any]:
    with session() as conn:
        cur = conn.execute(
            """
            INSERT INTO drafts (
                company_id, created_by, angle, provider, model, captions_json, caption,
                alt_text, image_path, linkedin_post_id, created_at,
                image_prompt, image_format, visual_style
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?, ?, ?)
            """,
            (
                company_id,
                created_by,
                angle,
                provider,
                model,
                json.dumps(captions),
                caption,
                alt_text,
                _now(),
                image_prompt,
                image_format,
                visual_style,
            ),
        )
        draft_id = int(cur.lastrowid)
    if platform or content_language or brief or facts:
        try:  # columns added by migration 0011; an older database simply skips them
            with session() as conn:
                conn.execute(
                    "UPDATE drafts SET platform = ?, content_language = ?, brief = ?, facts_json = ? WHERE id = ?",
                    (platform, content_language, brief, json.dumps(facts or [], ensure_ascii=False), draft_id),
                )
        except Exception:  # noqa: BLE001
            logging.getLogger("postroom.db").warning("Draft %s: channel/brief columns missing; run migrations",
                                                     draft_id)
    draft = get_draft(draft_id, company_id)
    if draft is None:
        raise RuntimeError("Draft was not saved")
    return draft


def update_draft(
    draft_id: int,
    company_id: int,
    *,
    caption: str | None = None,
    alt_text: str | None = None,
    image_path: str | None = None,
    linkedin_post_id: str | None = None,
    approved: int | None = None,
    image_prompt: str | None = None,
    image_format: str | None = None,
    visual_style: str | None = None,
    quality_report_json: str | None = None,
    image_key: str | None = None,
    image_storage: str | None = None,
    image_status: str | None = None,
    image_expires_at: str | None = None,
) -> None:
    fields: list[str] = []
    values: list[Any] = []
    if caption is not None:
        fields.append("caption = ?")
        values.append(caption)
    if alt_text is not None:
        fields.append("alt_text = ?")
        values.append(alt_text)
    if image_path is not None:
        fields.append("image_path = ?")
        values.append(image_path)
    if linkedin_post_id is not None:
        fields.append("linkedin_post_id = ?")
        values.append(linkedin_post_id)
    if approved is not None:
        fields.append("approved = ?")
        values.append(1 if approved else 0)
    if image_prompt is not None:
        fields.append("image_prompt = ?")
        values.append(image_prompt)
    if image_format is not None:
        fields.append("image_format = ?")
        values.append(image_format)
    if visual_style is not None:
        fields.append("visual_style = ?")
        values.append(visual_style)
    if quality_report_json is not None:
        fields.append("quality_report_json = ?")
        values.append(quality_report_json)
    if image_key is not None:
        fields.append("image_key = ?")
        values.append(image_key)
    if image_storage is not None:
        fields.append("image_storage = ?")
        values.append(image_storage)
    if image_status is not None:
        fields.append("image_status = ?")
        values.append(image_status)
    if image_expires_at is not None:
        fields.append("image_expires_at = ?")
        values.append(image_expires_at)
    if not fields:
        return
    values.extend([draft_id, company_id])
    content_change = caption is not None or image_key is not None
    before = get_draft(draft_id, company_id) if content_change else None
    with session() as conn:
        conn.execute(
            f"UPDATE drafts SET {', '.join(fields)} WHERE id = ? AND company_id = ?",
            values,
        )
    if before is not None:
        _track_draft_version(before, caption=caption, image_key=image_key, approved=approved)


def draft_fingerprint(caption: str | None, image_key: str | None) -> str:
    """The exact version a user approves: caption text plus the picture it goes with."""
    import hashlib

    raw = f"{(caption or '').strip()}|{(image_key or '').strip()}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def draft_approval_valid(draft: dict[str, Any] | None) -> bool:
    """Approved AND still the version that was approved. Any later edit to the caption or picture removes it."""
    if not draft or not draft.get("approved"):
        return False
    approved_hash = (draft.get("approved_hash") or "").strip()
    if not approved_hash:
        return True  # approved before versioning existed
    return approved_hash == draft_fingerprint(draft.get("caption"), draft.get("image_key"))


def _track_draft_version(before: dict[str, Any], *, caption: str | None, image_key: str | None,
                         approved: int | None) -> None:
    """Every caption or picture change is a new version; an edit made without approving removes approval."""
    log = logging.getLogger("postroom.db")
    new_caption = before.get("caption") if caption is None else caption
    new_key = before.get("image_key") if image_key is None else image_key
    cap_changed = caption is not None and (caption or "").strip() != (before.get("caption") or "").strip()
    pic_changed = image_key is not None and (image_key or "") != (before.get("image_key") or "")
    if not (cap_changed or pic_changed) and approved is None:
        return
    first_picture = pic_changed and not (before.get("image_key") or "") and not cap_changed
    version = int(before.get("version") or 1)
    if (cap_changed or pic_changed) and not first_picture:
        version += 1
    # Text columns: naive UTC ISO (an offset would make the SQL Server layer turn it into a datetime).
    now = datetime.now(timezone.utc).replace(tzinfo=None).isoformat(timespec="seconds")
    note = "caption edited" if cap_changed and not pic_changed else (
        "first picture" if first_picture else "new picture" if pic_changed and not cap_changed
        else "caption and picture changed" if cap_changed else "approved")
    try:
        with session() as conn:
            if approved:
                conn.execute(
                    "UPDATE drafts SET version = ?, approved_hash = ?, approved_at = ? WHERE id = ? AND company_id = ?",
                    (version, draft_fingerprint(new_caption, new_key), now, before["id"], before["company_id"]),
                )
                note = f"{note}, approved" if note != "approved" else note
            elif cap_changed or pic_changed:
                # Approval belongs to one exact version: an edit (without approving it again) removes it.
                conn.execute(
                    "UPDATE drafts SET version = ?, approved = 0, approved_hash = NULL WHERE id = ? AND company_id = ?",
                    (version, before["id"], before["company_id"]),
                )
            conn.execute(
                "INSERT INTO draft_versions (company_id, draft_id, version, caption, image_key, note, created_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?)",
                (before["company_id"], before["id"], version, new_caption, new_key, note[:200], now),
            )
    except Exception:  # noqa: BLE001 - columns from migration 0012; an older database keeps working
        log.debug("Draft versioning skipped (run migrations)", exc_info=True)


def list_draft_versions(draft_id: int, company_id: int) -> list[dict[str, Any]]:
    try:
        with session() as conn:
            rows = conn.execute(
                "SELECT version, caption, image_key, note, created_at FROM draft_versions "
                "WHERE draft_id = ? AND company_id = ? ORDER BY id",
                (int(draft_id), int(company_id)),
            ).fetchall()
    except Exception:  # noqa: BLE001
        return []
    return [dict(r) for r in rows]


def draft_published(draft: dict[str, Any] | None) -> dict[str, Any]:
    """Channels this draft is already live on: {platform: {url, post_id, at}}."""
    try:
        data = json.loads((draft or {}).get("published_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        data = {}
    return data if isinstance(data, dict) else {}


def record_draft_published(draft_id: int, company_id: int, platform: str, *, url: str | None,
                           post_id: str | None) -> None:
    draft = get_draft(draft_id, company_id)
    data = draft_published(draft)
    data[platform] = {"url": url or "", "post_id": post_id or "", "at": _now()}
    try:
        with session() as conn:
            conn.execute("UPDATE drafts SET published_json = ? WHERE id = ? AND company_id = ?",
                         (json.dumps(data), int(draft_id), int(company_id)))
    except Exception:  # noqa: BLE001
        logging.getLogger("postroom.db").debug("published_json missing (run migrations)", exc_info=True)


def claim_draft_publish_lock(draft_id: int, company_id: int, *, minutes: int = 5) -> bool:
    """A short lock so a double click or a retry while the first request is still running never posts twice."""
    from datetime import datetime, timedelta, timezone

    now = datetime.now(timezone.utc).replace(tzinfo=None)
    stale = (now - timedelta(minutes=minutes)).isoformat(timespec="seconds")
    try:
        with session() as conn:
            cur = conn.execute(
                "UPDATE drafts SET publish_lock_at = ? WHERE id = ? AND company_id = ? "
                "AND (publish_lock_at IS NULL OR publish_lock_at < ?)",
                (now.isoformat(timespec="seconds"), int(draft_id), int(company_id), stale),
            )
        return cur.rowcount == 1
    except Exception:  # noqa: BLE001
        return True


def profile_extra(company: dict[str, Any] | None) -> dict[str, Any]:
    """D-01 extras: business_type, languages (list), objective, blocked_wording (list)."""
    try:
        data = json.loads((company or {}).get("profile_extra_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    return {
        "business_type": str(data.get("business_type") or ""),
        "languages": [str(x) for x in data.get("languages") or [] if str(x) in ("en", "ar")],
        "objective": str(data.get("objective") or ""),
        "blocked_wording": [str(x) for x in data.get("blocked_wording") or [] if str(x).strip()],
    }


def profile_extra_raw(company: dict[str, Any] | None) -> dict[str, Any]:
    try:
        data = json.loads((company or {}).get("profile_extra_json") or "{}")
    except (json.JSONDecodeError, TypeError):
        data = {}
    return data if isinstance(data, dict) else {}


def set_profile_extra(company_id: int, extra: dict[str, Any]) -> None:
    """Saves the extras; keys not given (such as business_lines) keep their saved value."""
    with session() as conn:
        row = conn.execute("SELECT profile_extra_json FROM companies WHERE id = ?", (int(company_id),)).fetchone()
        try:
            current = json.loads((row[0] if row else None) or "{}")
        except (json.JSONDecodeError, TypeError):
            current = {}
        extra = {**(current if isinstance(current, dict) else {}), **extra}
        conn.execute("UPDATE companies SET profile_extra_json = ? WHERE id = ?",
                     (json.dumps(extra, ensure_ascii=False), int(company_id)))


def set_draft_overlay(draft_id: int, company_id: int, *, base_image_key: str, overlay: dict[str, Any] | None) -> None:
    with session() as conn:
        conn.execute("UPDATE drafts SET base_image_key = ?, overlay_json = ? WHERE id = ? AND company_id = ?",
                     (base_image_key, json.dumps(overlay, ensure_ascii=False) if overlay else None,
                      int(draft_id), int(company_id)))


def release_draft_publish_lock(draft_id: int, company_id: int) -> None:
    try:
        with session() as conn:
            conn.execute("UPDATE drafts SET publish_lock_at = NULL WHERE id = ? AND company_id = ?",
                         (int(draft_id), int(company_id)))
    except Exception:  # noqa: BLE001
        pass


def list_expired_image_drafts(now_iso: str, *, max_retries: int = 5) -> list[dict[str, Any]]:
    with session() as conn:
        rows = conn.execute(
            """
            SELECT id, company_id, image_key, image_path, image_status, image_expires_at, image_delete_attempts
            FROM drafts
            WHERE image_expires_at IS NOT NULL
              AND image_expires_at <= ?
              AND COALESCE(image_status, '') NOT IN ('PUBLISHING', 'DELETED')
              AND COALESCE(image_delete_attempts, 0) < ?
              AND (COALESCE(image_key, '') != '' OR COALESCE(image_path, '') != '')
            """,
            (now_iso, max_retries),
        ).fetchall()
    return [dict(row) for row in rows]


def list_active_image_keys() -> set[str]:
    with session() as conn:
        rows = conn.execute(
            """
            SELECT image_key FROM drafts
            WHERE image_key IS NOT NULL
              AND image_key != ''
              AND COALESCE(image_status, '') != 'DELETED'
            """
        ).fetchall()
    keys = {str(row["image_key"]) for row in rows}
    try:  # the original picture under a text layer is kept too (migration 0012)
        with session() as conn:
            base = conn.execute(
                "SELECT base_image_key FROM drafts WHERE base_image_key IS NOT NULL AND base_image_key != '' "
                "AND COALESCE(image_status, '') != 'DELETED'"
            ).fetchall()
        keys |= {str(r["base_image_key"]) for r in base}
    except Exception:  # noqa: BLE001
        pass
    return keys


def claim_image_for_expiry(draft_id: int, company_id: int, image_key: str, image_path: str, now_iso: str) -> bool:
    """Atomically move an expired image to EXPIRED, only if it is still expired, not being published,
    and still the same file (the user may have regenerated it since the cleanup query ran)."""
    with session() as conn:
        cur = conn.execute(
            """
            UPDATE drafts SET image_status = 'EXPIRED'
            WHERE id = ? AND company_id = ?
              AND image_expires_at IS NOT NULL AND image_expires_at <= ?
              AND COALESCE(image_status, '') NOT IN ('PUBLISHING', 'DELETED')
              AND COALESCE(image_key, '') = ? AND COALESCE(image_path, '') = ?
            """,
            (draft_id, company_id, now_iso, image_key or "", image_path or ""),
        )
    return cur.rowcount == 1


def mark_image_deleted(draft_id: int, company_id: int) -> None:
    with session() as conn:
        conn.execute(
            """
            UPDATE drafts
            SET image_status = 'DELETED',
                image_path = NULL,
                image_key = NULL,
                image_deleted_at = ?
            WHERE id = ? AND company_id = ? AND image_status = 'EXPIRED'
            """,
            (_now(), draft_id, company_id),
        )


def record_image_delete_failure(draft_id: int, company_id: int) -> None:
    with session() as conn:
        conn.execute(
            """
            UPDATE drafts
            SET image_delete_attempts = COALESCE(image_delete_attempts, 0) + 1
            WHERE id = ? AND company_id = ?
            """,
            (draft_id, company_id),
        )


def _draft_from_row(row: Any) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    raw = data.get("captions_json") or "[]"
    try:
        data["captions"] = json.loads(raw)
    except json.JSONDecodeError:
        data["captions"] = []
    try:
        data["facts"] = json.loads(data.get("facts_json") or "[]")
    except (json.JSONDecodeError, TypeError):
        data["facts"] = []
    raw_report = data.get("quality_report_json") or ""
    try:
        data["quality_report"] = json.loads(raw_report) if raw_report else None
    except json.JSONDecodeError:
        data["quality_report"] = None
    data["approval_valid"] = draft_approval_valid(data)
    data["published"] = draft_published(data)
    try:
        data["overlay"] = json.loads(data.get("overlay_json") or "null")
    except (json.JSONDecodeError, TypeError):
        data["overlay"] = None
    data.pop("publish_lock_at", None)
    return data


# ------------------------------------------------------------------------------------------
# Multi-tenant creative foundation (additive migration + tenant-isolated CRUD helpers)
# ------------------------------------------------------------------------------------------


def _assert_project_owned(conn: Any, company_id: int, project_id: int | None) -> None:
    if project_id is None:
        return
    row = conn.execute(
        "SELECT id FROM projects WHERE id = ? AND company_id = ?",
        (int(project_id), int(company_id)),
    ).fetchone()
    if not row:
        raise ValueError(f"Project {project_id} does not belong to company {company_id}.")


def _assert_character_owned(conn: Any, company_id: int, character_id: int) -> None:
    row = conn.execute(
        "SELECT id FROM characters WHERE id = ? AND company_id = ?",
        (int(character_id), int(company_id)),
    ).fetchone()
    if not row:
        raise ValueError(f"Character {character_id} does not belong to company {company_id}.")


def _assert_version_owned(conn: Any, company_id: int, character_id: int, version_id: int | None) -> None:
    if version_id is None:
        return
    row = conn.execute(
        "SELECT id FROM character_versions WHERE id = ? AND character_id = ? AND company_id = ?",
        (int(version_id), int(character_id), int(company_id)),
    ).fetchone()
    if not row:
        raise ValueError(
            f"Character version {version_id} does not belong to character {character_id} and company {company_id}."
        )


def _assert_job_owned(conn: Any, company_id: int, job_id: int | None) -> None:
    if job_id is None:
        return
    row = conn.execute(
        "SELECT id FROM video_jobs WHERE id = ? AND company_id = ?",
        (int(job_id), int(company_id)),
    ).fetchone()
    if not row:
        raise ValueError(f"Video job {job_id} does not belong to company {company_id}.")


# -- Company Brand Assets
def add_brand_asset(
    company_id: int,
    *,
    asset_type: str,
    storage_key: str,
    label: str = "",
    content_type: str = "",
    sha256: str | None = None,
    is_active: bool = True,
) -> dict[str, Any]:
    now = _now()
    with session() as conn:
        cur = conn.execute(
            """
            INSERT INTO company_brand_assets (
                company_id, asset_type, label, storage_key, content_type, sha256, is_active, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (int(company_id), asset_type, label, storage_key, content_type, sha256, int(is_active), now, now),
        )
        row = conn.execute(
            "SELECT * FROM company_brand_assets WHERE id = ? AND company_id = ?",
            (cur.lastrowid, int(company_id)),
        ).fetchone()
    return dict(row)


def get_active_brand_asset(company_id: int, asset_type: str = "logo") -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute(
            """
            SELECT * FROM company_brand_assets
            WHERE company_id = ? AND asset_type = ? AND is_active = 1
            ORDER BY id DESC LIMIT 1
            """,
            (int(company_id), asset_type),
        ).fetchone()
    return dict(row) if row else None


def get_character(character_id: int, company_id: int) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute("SELECT * FROM characters WHERE id = ? AND company_id = ?", (int(character_id), int(company_id))).fetchone()
    return dict(row) if row else None


def list_characters(company_id: int, *, project_id: int | None = None) -> list[dict[str, Any]]:
    with session() as conn:
        if project_id is not None:
            _assert_project_owned(conn, company_id, project_id)
            rows = conn.execute(
                "SELECT * FROM characters WHERE company_id = ? AND (project_id = ? OR project_id IS NULL) ORDER BY id DESC",
                (int(company_id), int(project_id)),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM characters WHERE company_id = ? ORDER BY id DESC", (int(company_id),)).fetchall()
    return [dict(r) for r in rows]


def list_character_versions(company_id: int, character_id: int) -> list[dict[str, Any]]:
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        rows = conn.execute(
            "SELECT * FROM character_versions WHERE company_id = ? AND character_id = ? ORDER BY version_number DESC",
            (int(company_id), int(character_id)),
        ).fetchall()
    return [dict(r) for r in rows]


def list_character_assets(company_id: int, character_id: int) -> list[dict[str, Any]]:
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        rows = conn.execute(
            "SELECT * FROM character_assets WHERE company_id = ? AND character_id = ? AND is_active = 1 ORDER BY id DESC",
            (int(company_id), int(character_id)),
        ).fetchall()
    return [dict(r) for r in rows]


def list_creative_memory(company_id: int, *, project_id: int | None = None, memory_type: str | None = None) -> list[dict[str, Any]]:
    with session() as conn:
        clauses = ["company_id = ?"]
        params: list[Any] = [int(company_id)]
        if project_id is not None:
            _assert_project_owned(conn, company_id, project_id)
            clauses.append("project_id = ?")
            params.append(int(project_id))
        else:
            clauses.append("project_id IS NULL")
        if memory_type:
            clauses.append("memory_type = ?")
            params.append(memory_type)
        rows = conn.execute(
            f"SELECT * FROM creative_memory WHERE {' AND '.join(clauses)} ORDER BY id DESC",
            params,
        ).fetchall()
    return [dict(r) for r in rows]


# ---------------------------------------------------------------------------
# Phase 2 Governance: Onboarding, OTP, Packages, Subscriptions, Audit & Usage
# ---------------------------------------------------------------------------


def get_company_by_login(identifier: str) -> dict[str, Any] | None:
    ident = (identifier or "").strip()
    if not ident:
        return None
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM companies WHERE LOWER(email) = LOWER(?) OR LOWER(username) = LOWER(?)",
            (ident, ident),
        ).fetchone()
    return _company_from_row(row, include_secret=True)


def get_company_by_username(username: str) -> dict[str, Any] | None:
    uname = (username or "").strip().lower()
    if not uname:
        return None
    with session() as conn:
        row = conn.execute("SELECT * FROM companies WHERE LOWER(username) = ?", (uname,)).fetchone()
    return _company_from_row(row)


def list_all_companies() -> list[dict[str, Any]]:
    with session() as conn:
        rows = conn.execute("SELECT * FROM companies ORDER BY id DESC").fetchall()
    return [_company_from_row(r) for r in rows if r is not None]  # type: ignore[misc]


def set_company_approval(
    company_id: int,
    *,
    approval_status: str,
    admin_id: int,
    reason: str = "",
) -> dict[str, Any] | None:
    now = _now()
    with session() as conn:
        conn.execute(
            "UPDATE companies SET approval_status = ?, approved_by = ?, approved_at = ?, suspension_reason = ? WHERE id = ?",
            (approval_status, admin_id, now if approval_status == "approved" else None, reason, int(company_id)),
        )
    return get_company(company_id)


def set_company_free_generation(company_id: int, enabled: bool) -> dict[str, Any] | None:
    with session() as conn:
        conn.execute(
            "UPDATE companies SET free_generation_enabled = ? WHERE id = ?",
            (1 if enabled else 0, int(company_id)),
        )
    return get_company(company_id)


def admin_update_company_fields(company_id: int, updates: dict[str, Any]) -> dict[str, Any] | None:
    allowed = {
        "company_name", "username", "contact_number", "account_type", "what_they_do",
        "audience", "offer", "proof", "voice", "brand_colors", "website",
        "approval_status", "suspension_reason", "free_generation_enabled", "is_admin",
    }
    cols = [(k, v) for k, v in updates.items() if k in allowed]
    if not cols:
        return get_company(company_id)
    set_clause = ", ".join(f"{k} = ?" for k, _ in cols)
    vals = [v for _, v in cols] + [int(company_id)]
    with session() as conn:
        conn.execute(f"UPDATE companies SET {set_clause} WHERE id = ?", vals)
    return get_company(company_id)


def list_packages(*, include_inactive: bool = False) -> list[dict[str, Any]]:
    with session() as conn:
        sql = "SELECT * FROM packages ORDER BY max_platforms ASC, id ASC" if include_inactive else "SELECT * FROM packages WHERE is_active = 1 ORDER BY max_platforms ASC, id ASC"
        rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def get_package(package_id: int | None = None, *, code: str | None = None) -> dict[str, Any] | None:
    with session() as conn:
        if package_id is not None:
            row = conn.execute("SELECT * FROM packages WHERE id = ?", (int(package_id),)).fetchone()
        elif code:
            row = conn.execute("SELECT * FROM packages WHERE code = ?", (code.strip().lower(),)).fetchone()
        else:
            return None
    return dict(row) if row else None


def create_or_update_package(
    *,
    code: str,
    name: str,
    max_platforms: int,
    duration_days: int,
    allow_free_generation: bool = True,
    allow_paid_ai: bool = False,
    is_active: bool = True,
    package_id: int | None = None,
    monthly_credits: int | None = None,
) -> dict[str, Any]:
    now = _now()
    clean_code = code.strip().lower()
    with session() as conn:
        if package_id is not None:
            conn.execute(
                "UPDATE packages SET code=?, name=?, max_platforms=?, duration_days=?, allow_free_generation=?, allow_paid_ai=?, is_active=?, updated_at=? WHERE id=?",
                (clean_code, name.strip(), int(max_platforms), int(duration_days), 1 if allow_free_generation else 0, 1 if allow_paid_ai else 0, 1 if is_active else 0, now, int(package_id)),
            )
            pid = int(package_id)
        else:
            cur = conn.execute(
                "INSERT INTO packages (code, name, max_platforms, duration_days, allow_free_generation, allow_paid_ai, is_active, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
                (clean_code, name.strip(), int(max_platforms), int(duration_days), 1 if allow_free_generation else 0, 1 if allow_paid_ai else 0, 1 if is_active else 0, now, now),
            )
            pid = int(cur.lastrowid)
        if monthly_credits is not None:
            conn.execute("UPDATE packages SET monthly_credits = ? WHERE id = ?", (max(0, int(monthly_credits)), pid))
    pkg = get_package(pid)
    if not pkg:
        raise RuntimeError("Package save failed")
    return pkg


def get_latest_subscription(company_id: int) -> dict[str, Any] | None:
    top_sql = "SELECT TOP (1) s.*, p.code AS package_code, p.name AS package_name, p.max_platforms, p.duration_days, p.allow_free_generation, p.allow_paid_ai, p.monthly_credits FROM subscriptions s JOIN packages p ON s.package_id = p.id WHERE s.company_id = ? ORDER BY s.id DESC"
    with session() as conn:
        row = conn.execute(top_sql, (int(company_id),)).fetchone()
    return dict(row) if row else None


def assign_or_renew_subscription(
    *,
    company_id: int,
    package_id: int,
    admin_id: int,
    duration_days: int | None = None,
    note: str = "",
) -> dict[str, Any]:
    """Assign a new subscription or renew an existing one atomically with subscription_events."""
    from datetime import timedelta

    pkg = get_package(package_id)
    if not pkg:
        raise ValueError("Package not found")
    days = int(duration_days if duration_days is not None else pkg["duration_days"])
    now_dt = datetime.now(timezone.utc)
    now_iso = now_dt.isoformat()
    latest = get_latest_subscription(company_id)

    with session() as conn:
        if latest and int(latest["package_id"]) == int(package_id) and str(latest["status"]) in ("active", "expired", "suspended"):
            prev_exp_raw = str(latest["expires_at"] or "")
            try:
                prev_dt = datetime.fromisoformat(prev_exp_raw.replace("Z", "+00:00"))
                if prev_dt.tzinfo is None:
                    prev_dt = prev_dt.replace(tzinfo=timezone.utc)
            except ValueError:
                prev_dt = now_dt
            base_dt = prev_dt if (str(latest["status"]) == "active" and prev_dt > now_dt) else now_dt
            new_exp_iso = (base_dt + timedelta(days=days)).isoformat()
            sub_id = int(latest["id"])
            conn.execute(
                "UPDATE subscriptions SET status = 'active', expires_at = ?, assigned_by = ?, notes = ?, updated_at = ? WHERE id = ?",
                (new_exp_iso, admin_id, note, now_iso, sub_id),
            )
            conn.execute(
                "INSERT INTO subscription_events (subscription_id, company_id, event_type, previous_expires_at, new_expires_at, actor_admin_id, note, created_at) VALUES (?, ?, 'renewed', ?, ?, ?, ?, ?)",
                (sub_id, int(company_id), prev_exp_raw or None, new_exp_iso, admin_id, note, now_iso),
            )
        else:
            # Supersede any prior active subscription cleanly
            conn.execute(
                "UPDATE subscriptions SET status = 'cancelled', updated_at = ? WHERE company_id = ? AND status = 'active'",
                (now_iso, int(company_id)),
            )
            new_exp_iso = (now_dt + timedelta(days=days)).isoformat()
            cur = conn.execute(
                "INSERT INTO subscriptions (company_id, package_id, status, starts_at, expires_at, assigned_by, notes, created_at, updated_at) VALUES (?, ?, 'active', ?, ?, ?, ?, ?, ?)",
                (int(company_id), int(package_id), now_iso, new_exp_iso, admin_id, note, now_iso, now_iso),
            )
            sub_id = int(cur.lastrowid)
            conn.execute(
                "INSERT INTO subscription_events (subscription_id, company_id, event_type, previous_expires_at, new_expires_at, actor_admin_id, note, created_at) VALUES (?, ?, 'assigned', NULL, ?, ?, ?, ?)",
                (sub_id, int(company_id), new_exp_iso, admin_id, note, now_iso),
            )
    sub = get_latest_subscription(company_id)
    if not sub:
        raise RuntimeError("Subscription save failed")
    return sub


def list_subscription_events(company_id: int | None = None, *, limit: int = 100) -> list[dict[str, Any]]:
    with session() as conn:
        if company_id is not None:
            sql = f"SELECT TOP ({int(limit)}) * FROM subscription_events WHERE company_id = ? ORDER BY id DESC"
            rows = conn.execute(sql, (int(company_id),)).fetchall()
        else:
            sql = f"SELECT TOP ({int(limit)}) * FROM subscription_events ORDER BY id DESC"
            rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def create_otp_challenge(*, target: str, channel: str, purpose: str, code_hash: str, expires_at: str, max_attempts: int = 5) -> int:
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO otp_challenges (target, channel, purpose, code_hash, attempts, max_attempts, expires_at, created_at) VALUES (?, ?, ?, ?, 0, ?, ?, ?)",
            (target.strip().lower(), channel.strip().lower(), purpose.strip().lower(), code_hash, int(max_attempts), expires_at, _now()),
        )
        return int(cur.lastrowid)


def count_recent_otp_sends(target: str, channel: str, since_iso: str) -> int:
    with session() as conn:
        row = conn.execute(
            "SELECT COUNT(*) AS cnt FROM otp_challenges WHERE target = ? AND channel = ? AND created_at >= ?",
            (target.strip().lower(), channel.strip().lower(), since_iso),
        ).fetchone()
    return int(row["cnt"]) if row else 0


def get_latest_otp_challenge(target: str, channel: str, purpose: str = "signup") -> dict[str, Any] | None:
    sql = "SELECT TOP (1) * FROM otp_challenges WHERE target = ? AND channel = ? AND purpose = ? AND verified_at IS NULL ORDER BY id DESC"
    with session() as conn:
        row = conn.execute(sql, (target.strip().lower(), channel.strip().lower(), purpose.strip().lower())).fetchone()
    return dict(row) if row else None


def increment_otp_attempts(challenge_id: int) -> None:
    with session() as conn:
        conn.execute("UPDATE otp_challenges SET attempts = attempts + 1 WHERE id = ?", (int(challenge_id),))


def mark_otp_verified(challenge_id: int) -> None:
    with session() as conn:
        conn.execute("UPDATE otp_challenges SET verified_at = ? WHERE id = ?", (_now(), int(challenge_id)))


def create_admin_notification(company_id: int, event_type: str, message: str) -> int:
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO admin_notifications (company_id, event_type, message, is_read, created_at) VALUES (?, ?, ?, 0, ?)",
            (int(company_id), event_type, message, _now()),
        )
        return int(cur.lastrowid)


def list_admin_notifications(*, unread_only: bool = False, limit: int = 50) -> list[dict[str, Any]]:
    where = "WHERE n.is_read = 0" if unread_only else ""
    sql = f"SELECT TOP ({int(limit)}) n.*, c.email, c.company_name FROM admin_notifications n JOIN companies c ON n.company_id = c.id {where} ORDER BY n.id DESC"
    with session() as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def mark_admin_notification_read(notif_id: int, admin_id: int) -> None:
    with session() as conn:
        conn.execute(
            "UPDATE admin_notifications SET is_read = 1, resolved_by = ?, resolved_at = ? WHERE id = ?",
            (int(admin_id), _now(), int(notif_id)),
        )


def insert_admin_audit_log(
    *,
    actor_admin_id: int,
    action: str,
    target_company_id: int | None = None,
    before: dict[str, Any] | None = None,
    after: dict[str, Any] | None = None,
    ip_address: str = "",
) -> int:
    """Append-only audit log writer (no update/delete helpers exist)."""
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO admin_audit_logs (actor_admin_id, target_company_id, action, before_json, after_json, ip_address, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (
                int(actor_admin_id),
                int(target_company_id) if target_company_id is not None else None,
                action,
                json.dumps(before or {}, ensure_ascii=False, default=str),
                json.dumps(after or {}, ensure_ascii=False, default=str),
                ip_address[:64],
                _now(),
            ),
        )
        return int(cur.lastrowid)


def list_admin_audit_logs(*, limit: int = 100) -> list[dict[str, Any]]:
    sql = f"SELECT TOP ({int(limit)}) l.*, a.email AS actor_email FROM admin_audit_logs l LEFT JOIN companies a ON l.actor_admin_id = a.id ORDER BY l.id DESC"
    with session() as conn:
        rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def insert_usage_event(
    *,
    company_id: int,
    resource_type: str,
    provider: str,
    model: str = "",
    ref_id: int | None = None,
    estimated_cost_usd: float = 0.0,
    actual_cost_usd: float | None = None,
    status: str = "completed",
) -> int:
    """Append-only usage event writer (no update/delete helpers exist)."""
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO usage_events (company_id, resource_type, provider, model, ref_id, estimated_cost_usd, actual_cost_usd, status, created_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)",
            (int(company_id), resource_type, provider, model, ref_id, float(estimated_cost_usd), actual_cost_usd, status, _now()),
        )
        return int(cur.lastrowid)


def count_usage_events_since(company_id: int, *, resource_type: str | None = None, since_iso: str) -> int:
    with session() as conn:
        if resource_type:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM usage_events WHERE company_id = ? AND resource_type = ? AND created_at >= ?",
                (int(company_id), resource_type, since_iso),
            ).fetchone()
        else:
            row = conn.execute(
                "SELECT COUNT(*) AS cnt FROM usage_events WHERE company_id = ? AND created_at >= ?",
                (int(company_id), since_iso),
            ).fetchone()
    return int(row["cnt"]) if row else 0


def list_usage_events(*, company_id: int | None = None, limit: int = 100) -> list[dict[str, Any]]:
    with session() as conn:
        if company_id is not None:
            sql = f"SELECT TOP ({int(limit)}) * FROM usage_events WHERE company_id = ? ORDER BY id DESC"
            rows = conn.execute(sql, (int(company_id),)).fetchall()
        else:
            sql = f"SELECT TOP ({int(limit)}) u.*, c.email, c.company_name FROM usage_events u JOIN companies c ON u.company_id = c.id ORDER BY u.id DESC"
            rows = conn.execute(sql).fetchall()
    return [dict(r) for r in rows]


def count_distinct_connected_platforms(company_id: int) -> list[str]:
    """Return sorted list of distinct connected social platform keys for ``company_id``."""
    platforms: set[str] = set()
    with session() as conn:
        li = conn.execute(
            "SELECT status FROM linkedin_connections WHERE company_id = ?",
            (int(company_id),),
        ).fetchone()
        if li and (li["status"] or "connected") == "connected":
            platforms.add("linkedin")
        rows = conn.execute(
            "SELECT DISTINCT LOWER(platform) AS p FROM social_connections WHERE company_id = ? AND COALESCE(status, 'connected') = 'connected'",
            (int(company_id),),
        ).fetchall()
        for r in rows:
            if r["p"]:
                platforms.add(str(r["p"]))
    return sorted(platforms)


def get_brand_kit(company_id: int) -> dict[str, Any]:
    """Return the tenant's brand kit, falling back to safe defaults from its company profile."""
    with session() as conn:
        try:
            row = conn.execute(
                "SELECT * FROM brand_kits WHERE company_id = ?",
                (int(company_id),),
            ).fetchone()
        except Exception:  # noqa: BLE001 — table might not exist yet on fresh MSSQL before Alembic
            row = None
        if row is not None:
            return dict(row)
        comp = conn.execute(
            "SELECT company_name, website, email, contact_number FROM companies WHERE id = ?",
            (int(company_id),),
        ).fetchone()
        c = dict(comp) if comp else {}
    return {
        "company_id": int(company_id),
        "display_name": str(c.get("company_name") or ""),
        "logo_path": None,
        "logo_light_path": None,
        "logo_dark_path": None,
        "primary_colour": "#16325C",
        "secondary_colour": "#0F8B8D",
        "website": str(c.get("website") or ""),
        "email": str(c.get("email") or ""),
        "phone": str(c.get("contact_number") or ""),
        "cta_text": "",
        "updated_at": "",
    }


def upsert_brand_kit(
    company_id: int,
    *,
    display_name: str,
    primary_colour: str,
    secondary_colour: str,
    website: str,
    email: str,
    phone: str,
    cta_text: str,
) -> dict[str, Any]:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    with session() as conn:
        cur = conn.execute(
            """
            UPDATE brand_kits
            SET display_name = ?, primary_colour = ?, secondary_colour = ?,
                website = ?, email = ?, phone = ?, cta_text = ?, updated_at = ?
            WHERE company_id = ?
            """,
            (
                display_name.strip(),
                primary_colour.strip() or "#16325C",
                secondary_colour.strip() or "#0F8B8D",
                website.strip(),
                email.strip(),
                phone.strip(),
                cta_text.strip(),
                now,
                int(company_id),
            ),
        )
        if cur.rowcount == 0:
            conn.execute(
                """
                INSERT INTO brand_kits (
                    company_id, display_name, primary_colour, secondary_colour,
                    website, email, phone, cta_text, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(company_id),
                    display_name.strip(),
                    primary_colour.strip() or "#16325C",
                    secondary_colour.strip() or "#0F8B8D",
                    website.strip(),
                    email.strip(),
                    phone.strip(),
                    cta_text.strip(),
                    now,
                ),
            )
    return get_brand_kit(company_id)


def update_brand_kit_logos(
    company_id: int,
    *,
    logo_path: str,
    logo_light_path: str,
    logo_dark_path: str,
) -> dict[str, Any]:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat(timespec="seconds")
    existing = get_brand_kit(company_id)
    with session() as conn:
        cur = conn.execute(
            """
            UPDATE brand_kits
            SET logo_path = ?, logo_light_path = ?, logo_dark_path = ?, updated_at = ?
            WHERE company_id = ?
            """,
            (logo_path, logo_light_path, logo_dark_path, now, int(company_id)),
        )
        if cur.rowcount == 0:
            conn.execute(
                """
                INSERT INTO brand_kits (
                    company_id, display_name, logo_path, logo_light_path, logo_dark_path,
                    primary_colour, secondary_colour, website, email, phone, cta_text, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(company_id),
                    existing.get("display_name") or "",
                    logo_path,
                    logo_light_path,
                    logo_dark_path,
                    existing.get("primary_colour") or "#16325C",
                    existing.get("secondary_colour") or "#0F8B8D",
                    existing.get("website") or "",
                    existing.get("email") or "",
                    existing.get("phone") or "",
                    existing.get("cta_text") or "",
                    now,
                ),
            )
    return get_brand_kit(company_id)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def create_content_item(
    company_id: int,
    *,
    created_by: int | None = None,
    kind: str = "video",
    title: str = "",
    caption: str = "",
    caption_variants_json: str | None = None,
    scene_plan_json: str | None = None,
    settings_json: str | None = None,
    media_key: str | None = None,
    thumbnail_key: str | None = None,
    content_type: str | None = None,
    size_bytes: int | None = None,
    duration_seconds: float | None = None,
    width: int | None = None,
    height: int | None = None,
    sha256: str | None = None,
    status: str = "draft",
) -> int:
    now = _now_iso()
    with session() as conn:
        row = conn.execute(
            """
                INSERT INTO content_items (
                    company_id, created_by, kind, title, caption, caption_variants_json,
                    scene_plan_json, settings_json, media_key, thumbnail_key, content_type,
                    size_bytes, duration_seconds, width, height, sha256, status, created_at, updated_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
            (
                int(company_id), created_by, kind, title, caption, caption_variants_json,
                scene_plan_json, settings_json, media_key, thumbnail_key, content_type,
                size_bytes, duration_seconds, width, height, sha256, status, now, now,
            ),
        ).fetchone()
        return int(row[0])
        cur = conn.execute(
            """
            INSERT INTO content_items (
                company_id, created_by, kind, title, caption, caption_variants_json,
                scene_plan_json, settings_json, media_key, thumbnail_key, content_type,
                size_bytes, duration_seconds, width, height, sha256, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(company_id), created_by, kind, title, caption, caption_variants_json,
                scene_plan_json, settings_json, media_key, thumbnail_key, content_type,
                size_bytes, duration_seconds, width, height, sha256, status, now, now,
            ),
        )
        return int(cur.lastrowid)


def update_content_item(item_id: int, company_id: int, **fields: Any) -> None:
    if not fields:
        return
    allowed = {
        "title", "caption", "caption_variants_json", "scene_plan_json", "settings_json",
        "media_key", "thumbnail_key", "content_type", "size_bytes", "duration_seconds",
        "width", "height", "sha256", "status",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    updates["updated_at"] = _now_iso()
    cols = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [int(item_id), int(company_id)]
    with session() as conn:
        conn.execute(f"UPDATE content_items SET {cols} WHERE id = ? AND company_id = ?", vals)


def record_publication(
    company_id: int,
    content_item_id: int,
    *,
    platform: str,
    account_id: str = "",
    status: str = "queued",
    external_post_id: str | None = None,
    external_url: str | None = None,
    error_code: str | None = None,
    error_message: str | None = None,
    scheduled_at: str | None = None,
    published_at: str | None = None,
) -> int:
    now = _now_iso()
    with session() as conn:
        row = conn.execute(
            """
                INSERT INTO publications (
                    company_id, content_item_id, platform, account_id, status,
                    external_post_id, external_url, error_code, error_message,
                    scheduled_at, published_at, created_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
            (
                int(company_id), int(content_item_id), platform, account_id, status,
                external_post_id, external_url, error_code, error_message,
                scheduled_at, published_at, now,
            ),
        ).fetchone()
        return int(row[0])
        cur = conn.execute(
            """
            INSERT INTO publications (
                company_id, content_item_id, platform, account_id, status,
                external_post_id, external_url, error_code, error_message,
                scheduled_at, published_at, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(company_id), int(content_item_id), platform, account_id, status,
                external_post_id, external_url, error_code, error_message,
                scheduled_at, published_at, now,
            ),
        )
        return int(cur.lastrowid)


def update_publication(pub_id: int, company_id: int, **fields: Any) -> None:
    allowed = {
        "status", "external_post_id", "external_url", "error_code",
        "error_message", "scheduled_at", "published_at",
    }
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return
    cols = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [int(pub_id), int(company_id)]
    with session() as conn:
        conn.execute(f"UPDATE publications SET {cols} WHERE id = ? AND company_id = ?", vals)


def list_content_history(
    company_id: int | None,
    *,
    page: int = 1,
    per_page: int = 25,
    date_from: str | None = None,
    date_to: str | None = None,
    days: int | None = None,
    platform: str | None = None,
    status: str | None = None,
    created_by: int | None = None,
    q: str | None = None,
    include_deleted: bool = False,
) -> dict[str, Any]:
    from datetime import timedelta

    page = max(1, int(page))
    per_page = max(1, min(100, int(per_page)))
    where = ["1=1"]
    if not include_deleted:
        where.append("ci.deleted_at IS NULL")
    params: list[Any] = []
    if company_id is not None:
        where.append("ci.company_id = ?")
        params.append(int(company_id))
    if days is not None and int(days) > 0 and not date_from:
        date_from = (datetime.now(timezone.utc) - timedelta(days=int(days))).isoformat(timespec="seconds")
    if date_from:
        where.append("ci.created_at >= ?")
        params.append(str(date_from))
    if date_to:
        where.append("ci.created_at <= ?")
        params.append(str(date_to))
    if status:
        where.append("ci.status = ?")
        params.append(str(status))
    if created_by is not None:
        where.append("ci.created_by = ?")
        params.append(int(created_by))
    if platform and platform != "all":
        where.append(
            "EXISTS (SELECT 1 FROM publications p WHERE p.content_item_id = ci.id AND LOWER(p.platform) = LOWER(?))"
        )
        params.append(str(platform))
    if q:
        where.append("(LOWER(ci.title) LIKE ? OR LOWER(ci.caption) LIKE ?)")
        like = f"%{q.strip().lower()}%"
        params.extend([like, like])

    where_sql = " AND ".join(where)
    offset = (page - 1) * per_page

    with session() as conn:
        total_row = conn.execute(f"SELECT COUNT(*) AS cnt FROM content_items ci WHERE {where_sql}", params).fetchone()
        total = int(total_row["cnt"]) if total_row else 0
        sql = (
            f"SELECT ci.* FROM content_items ci WHERE {where_sql} "
            f"ORDER BY ci.created_at DESC, ci.id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
        )
        rows = conn.execute(sql, params + [offset, per_page]).fetchall()
        items = [dict(r) for r in rows]
        for item in items:
            pubs = conn.execute(
                "SELECT * FROM publications WHERE content_item_id = ? ORDER BY id DESC",
                (int(item["id"]),),
            ).fetchall()
            item["publications"] = [dict(p) for p in pubs]

    total_pages = max(1, (total + per_page - 1) // per_page)
    return {
        "items": items,
        "total": total,
        "page": page,
        "per_page": per_page,
        "total_pages": total_pages,
    }


def create_or_update_bg_job(
    job_id: str,
    company_id: int,
    *,
    job_type: str = "generic",
    status: str = "queued",
    progress_pct: int = 0,
    current_step: str = "",
    payload_json: str | None = None,
    result_json: str | None = None,
    logs_json: str | None = None,
    error_message: str | None = None,
) -> dict[str, Any]:
    now = _now_iso()
    with session() as conn:
        existing = conn.execute("SELECT id FROM background_jobs WHERE id = ?", (str(job_id),)).fetchone()
        if existing:
            conn.execute(
                """
                UPDATE background_jobs
                SET status = ?, progress_pct = ?, current_step = ?,
                    result_json = COALESCE(?, result_json),
                    logs_json = COALESCE(?, logs_json),
                    error_message = ?, updated_at = ?
                WHERE id = ? AND company_id = ?
                """,
                (
                    status, int(progress_pct), current_step, result_json, logs_json,
                    error_message, now, str(job_id), int(company_id),
                ),
            )
        else:
            conn.execute(
                """
                INSERT INTO background_jobs (
                    id, company_id, job_type, status, progress_pct, current_step,
                    payload_json, result_json, logs_json, error_message, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    str(job_id), int(company_id), job_type, status, int(progress_pct), current_step,
                    payload_json, result_json, logs_json, error_message, now, now,
                ),
            )
    return get_bg_job(job_id, company_id=company_id) or {}


def get_bg_job(job_id: str, company_id: int | None = None) -> dict[str, Any] | None:
    with session() as conn:
        if company_id is not None:
            row = conn.execute(
                "SELECT * FROM background_jobs WHERE id = ? AND company_id = ?",
                (str(job_id), int(company_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM background_jobs WHERE id = ?", (str(job_id),)).fetchone()
    return dict(row) if row else None


def record_audit_log(
    *,
    actor_id: int | None = None,
    actor_email: str = "",
    action: str,
    target_type: str = "",
    target_id: str = "",
    company_id: int | None = None,
    ip_address: str = "",
    user_agent: str = "",
    details_json: str | None = None,
) -> int:
    now = _now_iso()
    with session() as conn:
        row = conn.execute(
            """
                INSERT INTO audit_logs (
                    actor_id, actor_email, action, target_type, target_id,
                    company_id, ip_address, user_agent, details_json, created_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
            (
                actor_id, actor_email, action, target_type, str(target_id),
                company_id, ip_address, user_agent[:500], details_json, now,
            ),
        ).fetchone()
        return int(row[0])
        cur = conn.execute(
            """
            INSERT INTO audit_logs (
                actor_id, actor_email, action, target_type, target_id,
                company_id, ip_address, user_agent, details_json, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                actor_id, actor_email, action, target_type, str(target_id),
                company_id, ip_address, user_agent[:500], details_json, now,
            ),
        )
        return int(cur.lastrowid)


def list_audit_logs(
    *,
    company_id: int | None = None,
    action: str | None = None,
    limit: int = 200,
) -> list[dict[str, Any]]:
    where = ["1=1"]
    params: list[Any] = []
    if company_id is not None:
        where.append("company_id = ?")
        params.append(int(company_id))
    if action:
        where.append("action = ?")
        params.append(str(action))
    where_sql = " AND ".join(where)
    with session() as conn:
        sql = f"SELECT TOP ({int(limit)}) * FROM audit_logs WHERE {where_sql} ORDER BY id DESC"
        rows = conn.execute(sql, params).fetchall()
    return [dict(r) for r in rows]


def get_user_by_email(email: str) -> dict[str, Any] | None:
    norm = (email or "").strip().lower()
    if not norm:
        return None
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE LOWER(email) = ? AND deleted_at IS NULL",
            (norm,),
        ).fetchone()
    return dict(row) if row else None


def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE id = ? AND deleted_at IS NULL",
            (int(user_id),),
        ).fetchone()
    return dict(row) if row else None


def create_user(
    *,
    company_id: int | None,
    name: str,
    email: str,
    password_hash: str,
    role: str = "member",
    must_change_password: bool = False,
) -> dict[str, Any]:
    now = _now_iso()
    norm_email = (email or "").strip().lower()
    with session() as conn:
        row = conn.execute(
            """
                INSERT INTO users (
                    company_id, name, email, password_hash, role,
                    must_change_password, is_active, failed_logins, created_at, updated_at
                )
                OUTPUT INSERTED.id
                VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?, ?)
                """,
            (company_id, name, norm_email, password_hash, role, 1 if must_change_password else 0, now, now),
        ).fetchone()
        uid = int(row[0])
    return get_user_by_id(uid) or {}


def update_user_login_state(user_id: int, *, failed_logins: int | None = None, locked_until: str | None = None, clear_lock: bool = False) -> None:
    now = _now_iso()
    with session() as conn:
        if clear_lock:
            conn.execute(
                "UPDATE users SET failed_logins = 0, locked_until = NULL, updated_at = ? WHERE id = ?",
                (now, int(user_id)),
            )
        elif failed_logins is not None:
            conn.execute(
                "UPDATE users SET failed_logins = ?, locked_until = ?, updated_at = ? WHERE id = ?",
                (int(failed_logins), locked_until, now, int(user_id)),
            )


def list_users_for_company(company_id: int | None = None) -> list[dict[str, Any]]:
    with session() as conn:
        if company_id is not None:
            rows = conn.execute(
                "SELECT id, company_id, name, email, role, must_change_password, is_active, failed_logins, locked_until, created_at, updated_at FROM users WHERE company_id = ? AND deleted_at IS NULL ORDER BY id DESC",
                (int(company_id),),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT id, company_id, name, email, role, must_change_password, is_active, failed_logins, locked_until, created_at, updated_at FROM users WHERE deleted_at IS NULL ORDER BY id DESC"
            ).fetchall()
    return [dict(r) for r in rows]


def soft_delete_user(user_id: int) -> None:
    now = _now_iso()
    with session() as conn:
        conn.execute(
            "UPDATE users SET deleted_at = ?, is_active = 0, updated_at = ? WHERE id = ?",
            (now, now, int(user_id)),
        )


def get_company_x_mode(company_id: int) -> dict[str, Any]:
    with session() as conn:
        row = conn.execute(
            "SELECT x_mode, allow_x_links FROM companies WHERE id = ?",
            (int(company_id),),
        ).fetchone()
    if not row:
        return {"x_mode": "share", "allow_x_links": True}
    return {
        "x_mode": (row["x_mode"] or "share"),
        "allow_x_links": bool(row["allow_x_links"]) if row["allow_x_links"] is not None else True,
    }


def set_company_x_mode(company_id: int, x_mode: str, allow_x_links: bool | None = None) -> dict[str, Any]:
    raw = str(x_mode or "").strip().lower()
    mode = raw if raw in ("share", "api", "selenium") else "share"
    with session() as conn:
        if allow_x_links is not None:
            conn.execute(
                "UPDATE companies SET x_mode = ?, allow_x_links = ? WHERE id = ?",
                (mode, 1 if allow_x_links else 0, int(company_id)),
            )
        else:
            conn.execute(
                "UPDATE companies SET x_mode = ? WHERE id = ?",
                (mode, int(company_id)),
            )
    return get_company_x_mode(company_id)


def find_content_item_by_ref(
    company_id: int,
    *,
    video_job_id: int | None = None,
    draft_id: int | None = None,
) -> dict[str, Any] | None:
    """Find a content_items row linked via settings_json to a video_job_id or draft_id."""
    if video_job_id is None and draft_id is None:
        return None
    with session() as conn:
        rows = conn.execute(
            "SELECT * FROM content_items WHERE company_id = ? ORDER BY id DESC",
            (int(company_id),),
        ).fetchall()
    for r in rows:
        d = dict(r)
        raw = d.get("settings_json") or ""
        if not raw:
            continue
        try:
            meta = json.loads(raw)
        except Exception:
            continue
        if video_job_id is not None and meta.get("video_job_id") == int(video_job_id):
            return d
        if draft_id is not None and meta.get("draft_id") == int(draft_id):
            return d
    return None


def update_user_password(user_id: int, password_hash: str, *, clear_must_change: bool = True) -> None:
    now = _now_iso()
    with session() as conn:
        if clear_must_change:
            conn.execute(
                "UPDATE users SET password_hash = ?, must_change_password = 0, updated_at = ? WHERE id = ?",
                (password_hash, now, int(user_id)),
            )
        else:
            conn.execute(
                "UPDATE users SET password_hash = ?, updated_at = ? WHERE id = ?",
                (password_hash, now, int(user_id)),
            )


def update_user_fields(
    user_id: int,
    *,
    name: str | None = None,
    role: str | None = None,
    is_active: bool | None = None,
    company_id: int | None = None,
    must_change_password: bool | None = None,
) -> dict[str, Any] | None:
    updates: dict[str, Any] = {}
    if name is not None:
        updates["name"] = name.strip()
    if role is not None:
        updates["role"] = role.strip().lower()
    if is_active is not None:
        updates["is_active"] = 1 if is_active else 0
    if company_id is not None:
        updates["company_id"] = int(company_id)
    if must_change_password is not None:
        updates["must_change_password"] = 1 if must_change_password else 0
    if not updates:
        return get_user_by_id(user_id)
    updates["updated_at"] = _now_iso()
    cols = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [int(user_id)]
    with session() as conn:
        conn.execute(f"UPDATE users SET {cols} WHERE id = ?", vals)
    return get_user_by_id(user_id)




# ------------------------------------------------------------------------------------------
# Structured offers and approved facts (migration 0011)
# ------------------------------------------------------------------------------------------


def company_offers(company: dict[str, Any] | None) -> tuple[list[dict[str, Any]], list[str]]:
    """(offers, approved facts) saved on the company; empty lists when none or before the migration."""
    company = company or {}
    try:
        offers = json.loads(company.get("offers_json") or "[]")
    except (json.JSONDecodeError, TypeError):
        offers = []
    try:
        facts = json.loads(company.get("approved_facts_json") or "[]")
    except (json.JSONDecodeError, TypeError):
        facts = []
    offers = [o for o in offers if isinstance(o, dict) and str(o.get("name") or "").strip()]
    facts = [str(f).strip() for f in facts if str(f).strip()]
    return offers, facts


def set_company_offers(company_id: int, offers: list[dict[str, Any]], facts: list[str]) -> None:
    with session() as conn:
        conn.execute(
            "UPDATE companies SET offers_json = ?, approved_facts_json = ? WHERE id = ?",
            (json.dumps(offers, ensure_ascii=False), json.dumps(facts, ensure_ascii=False), int(company_id)),
        )
