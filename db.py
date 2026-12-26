from __future__ import annotations

import json
import os
import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterator

DATA_DIR = Path(__file__).resolve().parent / ".data"
DB_PATH = DATA_DIR / "app.db"
_ready: set[str] = set()

SCHEMA = """
CREATE TABLE IF NOT EXISTS companies (
    id INTEGER PRIMARY KEY,
    email TEXT UNIQUE NOT NULL,
    password_hash TEXT NOT NULL,
    company_name TEXT NOT NULL,
    what_they_do TEXT NOT NULL,
    audience TEXT NOT NULL,
    offer TEXT NOT NULL,
    proof TEXT NOT NULL,
    voice TEXT NOT NULL,
    brand_colors TEXT NOT NULL,
    website TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS linkedin_connections (
    company_id INTEGER PRIMARY KEY,
    access_token TEXT NOT NULL,
    member_sub TEXT,
    display_name TEXT,
    email TEXT,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE TABLE IF NOT EXISTS oauth_states (
    state TEXT PRIMARY KEY,
    company_id INTEGER NOT NULL,
    created_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE TABLE IF NOT EXISTS password_reset_tokens (
    token TEXT PRIMARY KEY,
    company_id INTEGER NOT NULL,
    expires_at TEXT NOT NULL,
    used INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE TABLE IF NOT EXISTS drafts (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    angle TEXT,
    provider TEXT,
    model TEXT,
    captions_json TEXT,
    caption TEXT,
    alt_text TEXT,
    image_path TEXT,
    linkedin_post_id TEXT,
    approved INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE INDEX IF NOT EXISTS idx_drafts_company ON drafts(company_id, id DESC);

CREATE TABLE IF NOT EXISTS video_jobs (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    idempotency_key TEXT,
    provider TEXT NOT NULL,
    model TEXT NOT NULL,
    generation_mode TEXT NOT NULL,
    prompt TEXT NOT NULL,
    settings_json TEXT NOT NULL,
    estimated_cost_usd REAL NOT NULL,
    actual_cost_usd REAL,
    cost_approved INTEGER NOT NULL DEFAULT 0,
    status TEXT NOT NULL,
    worker_id TEXT,
    claimed_at TEXT,
    provider_request_id TEXT,
    uploaded_urls_json TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    max_attempts INTEGER NOT NULL DEFAULT 3,
    next_retry_at TEXT,
    error_code TEXT,
    error_message TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    expires_at TEXT,
    completed_at TEXT,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE INDEX IF NOT EXISTS idx_video_jobs_company ON video_jobs(company_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_video_jobs_status ON video_jobs(status, next_retry_at, id ASC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_video_jobs_idempotency
    ON video_jobs(company_id, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

CREATE TABLE IF NOT EXISTS video_assets (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    asset_type TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    content_type TEXT NOT NULL,
    size_bytes INTEGER NOT NULL DEFAULT 0,
    sha256 TEXT,
    status TEXT NOT NULL,
    expires_at TEXT,
    delete_attempts INTEGER NOT NULL DEFAULT 0,
    deleted_at TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (job_id) REFERENCES video_jobs(id),
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE INDEX IF NOT EXISTS idx_video_assets_job ON video_assets(job_id, id DESC);
CREATE INDEX IF NOT EXISTS idx_video_assets_status_exp ON video_assets(status, expires_at);

CREATE TABLE IF NOT EXISTS social_connections (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    platform TEXT NOT NULL,
    account_id TEXT NOT NULL,
    account_name TEXT,
    access_token_enc TEXT NOT NULL,
    refresh_token_enc TEXT,
    scopes TEXT,
    expires_at TEXT,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id),
    UNIQUE(company_id, platform, account_id)
);

CREATE INDEX IF NOT EXISTS idx_social_conn_company ON social_connections(company_id, platform);

CREATE TABLE IF NOT EXISTS video_publications (
    id INTEGER PRIMARY KEY,
    job_id INTEGER NOT NULL,
    company_id INTEGER NOT NULL,
    platform TEXT NOT NULL,
    idempotency_key TEXT,
    caption TEXT,
    status TEXT NOT NULL,
    platform_post_id TEXT,
    platform_post_url TEXT,
    warnings_json TEXT,
    error_message TEXT,
    attempt_count INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    published_at TEXT,
    FOREIGN KEY (job_id) REFERENCES video_jobs(id),
    FOREIGN KEY (company_id) REFERENCES companies(id)
);

CREATE INDEX IF NOT EXISTS idx_video_pub_job ON video_publications(job_id, platform, id DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_video_pub_idempotency
    ON video_publications(company_id, job_id, platform, idempotency_key)
    WHERE idempotency_key IS NOT NULL;

-- Developer-app credentials for each social platform (one row per app: linkedin, meta, tiktok, x).
-- Entered by a workspace admin on the Platform setup page; the secret is AES-256-GCM encrypted.
CREATE TABLE IF NOT EXISTS platform_apps (
    app TEXT PRIMARY KEY,
    client_id TEXT NOT NULL,
    client_secret_enc TEXT NOT NULL,
    secret_last4 TEXT,
    redirect_uri TEXT,
    extra_json TEXT,
    updated_by INTEGER,
    updated_at TEXT NOT NULL
);

-- OAuth results that need a choice from the user (which Facebook Page / LinkedIn Page to connect).
-- payload_enc holds the candidate accounts *with their tokens*, encrypted; it expires after 30 minutes.
CREATE TABLE IF NOT EXISTS oauth_pending (
    company_id INTEGER NOT NULL,
    app TEXT NOT NULL,
    payload_enc TEXT NOT NULL,
    created_at TEXT NOT NULL,
    PRIMARY KEY (company_id, app),
    FOREIGN KEY (company_id) REFERENCES companies(id)
);
"""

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


def connect() -> Any:
    if is_mssql():
        from db_engine import MssqlCompatConnection

        return MssqlCompatConnection(_get_mssql_engine())
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA busy_timeout = 30000")
    conn.execute("PRAGMA foreign_keys = ON")
    key = str(DB_PATH.resolve())
    if key not in _ready:
        # journal_mode is persistent in the database file, so set it once per
        # process. Re-issuing it on every connect needs an exclusive lock and
        # raised "database is locked" under concurrent worker/web traffic.
        journal_mode = os.getenv("SQLITE_JOURNAL_MODE", "WAL").strip().upper()
        if journal_mode in ("WAL", "DELETE", "TRUNCATE", "PERSIST") and str(DB_PATH) != ":memory:":
            try:
                conn.execute(f"PRAGMA journal_mode = {journal_mode}")
            except sqlite3.OperationalError:
                pass  # another connection holds a lock; the mode is already set or will be next start
        conn.executescript(SCHEMA)
        _migrate(conn)
        _ready.add(key)
    return conn


@contextmanager
def session() -> Iterator[sqlite3.Connection]:
    conn = connect()
    try:
        yield conn
        conn.commit()
    finally:
        conn.close()


def init_db() -> None:
    with session():
        return None


def _migrate(conn: sqlite3.Connection) -> None:
    columns = {row[1] for row in conn.execute("PRAGMA table_info(drafts)")}
    migrations = {
        "approved": "ALTER TABLE drafts ADD COLUMN approved INTEGER NOT NULL DEFAULT 0",
        "image_prompt": "ALTER TABLE drafts ADD COLUMN image_prompt TEXT",
        "image_format": "ALTER TABLE drafts ADD COLUMN image_format TEXT",
        "visual_style": "ALTER TABLE drafts ADD COLUMN visual_style TEXT",
        "quality_report_json": "ALTER TABLE drafts ADD COLUMN quality_report_json TEXT",
        "image_key": "ALTER TABLE drafts ADD COLUMN image_key TEXT",
        "image_storage": "ALTER TABLE drafts ADD COLUMN image_storage TEXT",
        "image_status": "ALTER TABLE drafts ADD COLUMN image_status TEXT",
        "image_expires_at": "ALTER TABLE drafts ADD COLUMN image_expires_at TEXT",
        "image_delete_attempts": "ALTER TABLE drafts ADD COLUMN image_delete_attempts INTEGER NOT NULL DEFAULT 0",
        "image_deleted_at": "ALTER TABLE drafts ADD COLUMN image_deleted_at TEXT",
    }
    for col, sql in migrations.items():
        if col not in columns:
            conn.execute(sql)
    _migrate_social(conn)
    _migrate_tenant_foundation(conn)
    _migrate_v3_governance(conn)
    _migrate_brand_kits(conn)
    _migrate_phase1_3_tables(conn)
    from services.governance import ensure_sqlite_tables

    ensure_sqlite_tables(conn)


def _add_columns(conn: sqlite3.Connection, table: str, columns: dict[str, str]) -> set[str]:
    """Add missing columns; returns the names that were added."""
    existing = {row[1] for row in conn.execute(f"PRAGMA table_info({table})")}
    if not existing:
        return set()
    added: set[str] = set()
    for col, decl in columns.items():
        if col not in existing:
            conn.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")
            added.add(col)
    return added


def _migrate_social(conn: sqlite3.Connection) -> None:
    # Admin concept: one admin manages the platform apps. On an existing database the oldest company
    # (lowest id) becomes the admin; on a new database the first company to register does (create_company).
    if "is_admin" in _add_columns(conn, "companies", {"is_admin": "INTEGER NOT NULL DEFAULT 0"}):
        conn.execute("UPDATE companies SET is_admin = 1 WHERE id = (SELECT MIN(id) FROM companies)")
    _add_columns(conn, "companies", {"is_super_admin": "INTEGER NOT NULL DEFAULT 0"})
    # OAuth state now remembers which platform it belongs to, the PKCE verifier (encrypted), and where
    # to send the user afterwards.
    _add_columns(
        conn,
        "oauth_states",
        {"platform": "TEXT NOT NULL DEFAULT 'linkedin'", "code_verifier_enc": "TEXT", "return_to": "TEXT"},
    )
    # Connection health: 'connected' or 'needs_reconnect' (token refresh failed / token expired).
    _add_columns(
        conn,
        "social_connections",
        {"status": "TEXT NOT NULL DEFAULT 'connected'", "status_message": "TEXT", "refresh_expires_at": "TEXT"},
    )
    _add_columns(
        conn,
        "linkedin_connections",
        {
            "refresh_token": "TEXT",
            "expires_at": "TEXT",
            "refresh_expires_at": "TEXT",
            "scopes": "TEXT",
            "status": "TEXT NOT NULL DEFAULT 'connected'",
            "status_message": "TEXT",
        },
    )


def _company_from_row(row: Any, *, include_secret: bool = False) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    if not include_secret:
        data.pop("password_hash", None)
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
    return _company_from_row(row)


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


def pop_oauth_state(state: str, *, max_age_seconds: int = OAUTH_STATE_TTL_SECONDS) -> int | None:
    """Atomically consume an OAuth state. Expired states (default 10 minutes) are rejected and purged."""
    record = pop_oauth_state_record(state, max_age_seconds=max_age_seconds)
    return int(record["company_id"]) if record else None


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
        except sqlite3.Error:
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
    with session() as conn:
        conn.execute(
            f"UPDATE drafts SET {', '.join(fields)} WHERE id = ? AND company_id = ?",
            values,
        )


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
    return {str(row["image_key"]) for row in rows}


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


def _draft_from_row(row: sqlite3.Row | None) -> dict[str, Any] | None:
    if row is None:
        return None
    data = dict(row)
    raw = data.get("captions_json") or "[]"
    try:
        data["captions"] = json.loads(raw)
    except json.JSONDecodeError:
        data["captions"] = []
    raw_report = data.get("quality_report_json") or ""
    try:
        data["quality_report"] = json.loads(raw_report) if raw_report else None
    except json.JSONDecodeError:
        data["quality_report"] = None
    return data


# ------------------------------------------------------------------------------------------
# Multi-tenant creative foundation (additive migration + tenant-isolated CRUD helpers)
# ------------------------------------------------------------------------------------------

TENANT_FOUNDATION_SCHEMA = """
CREATE TABLE IF NOT EXISTS projects (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    name TEXT NOT NULL,
    objective TEXT,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id),
    UNIQUE (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_projects_company ON projects(company_id, status, id DESC);

CREATE TABLE IF NOT EXISTS company_brand_assets (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    asset_type TEXT NOT NULL,
    label TEXT,
    storage_key TEXT NOT NULL,
    content_type TEXT,
    sha256 TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id)
);
CREATE INDEX IF NOT EXISTS idx_brand_assets_company ON company_brand_assets(company_id, asset_type, is_active);

CREATE TABLE IF NOT EXISTS characters (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    project_id INTEGER,
    name TEXT NOT NULL,
    role TEXT,
    gender TEXT,
    cultural_context TEXT,
    personality TEXT,
    voice_config_json TEXT,
    restrictions_json TEXT,
    active_version_id INTEGER,
    status TEXT NOT NULL DEFAULT 'active',
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id),
    FOREIGN KEY (company_id, project_id) REFERENCES projects(company_id, id),
    UNIQUE (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_characters_company ON characters(company_id, project_id, status);

CREATE TABLE IF NOT EXISTS character_versions (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    character_id INTEGER NOT NULL,
    version_number INTEGER NOT NULL,
    appearance_description TEXT NOT NULL,
    clothing_json TEXT,
    accessories_json TEXT,
    dialogue_style TEXT,
    approved INTEGER NOT NULL DEFAULT 0,
    approved_at TEXT,
    change_note TEXT,
    created_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id),
    FOREIGN KEY (company_id, character_id) REFERENCES characters(company_id, id),
    UNIQUE (company_id, character_id, version_number),
    UNIQUE (company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_char_versions_char ON character_versions(company_id, character_id, version_number DESC);

CREATE TABLE IF NOT EXISTS character_assets (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    character_id INTEGER NOT NULL,
    version_id INTEGER,
    view_type TEXT NOT NULL,
    storage_key TEXT NOT NULL,
    content_type TEXT,
    sha256 TEXT,
    is_active INTEGER NOT NULL DEFAULT 1,
    created_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id),
    FOREIGN KEY (company_id, character_id) REFERENCES characters(company_id, id),
    FOREIGN KEY (company_id, version_id) REFERENCES character_versions(company_id, id)
);
CREATE INDEX IF NOT EXISTS idx_char_assets_char ON character_assets(company_id, character_id, view_type);

CREATE TABLE IF NOT EXISTS creative_memory (
    id INTEGER PRIMARY KEY,
    company_id INTEGER NOT NULL,
    project_id INTEGER,
    memory_type TEXT NOT NULL,
    memory_key TEXT NOT NULL,
    value_json TEXT NOT NULL,
    source TEXT NOT NULL DEFAULT 'user',
    source_job_id INTEGER,
    is_approved INTEGER NOT NULL DEFAULT 0,
    is_locked INTEGER NOT NULL DEFAULT 0,
    created_at TEXT NOT NULL,
    updated_at TEXT NOT NULL,
    FOREIGN KEY (company_id) REFERENCES companies(id),
    FOREIGN KEY (company_id, project_id) REFERENCES projects(company_id, id),
    FOREIGN KEY (source_job_id) REFERENCES video_jobs(id)
);
CREATE INDEX IF NOT EXISTS idx_creative_memory_lookup
    ON creative_memory(company_id, project_id, memory_type, is_locked);
"""


def _migrate_tenant_foundation(conn: sqlite3.Connection) -> None:
    """Safely and idempotently apply additive multi-tenant tables, columns, and BlueLedger seed."""
    conn.executescript(TENANT_FOUNDATION_SCHEMA)
    # Check existing columns before adding nullable project_id to legacy tables.
    _add_columns(conn, "drafts", {"project_id": "INTEGER NULL"})
    _add_columns(conn, "video_jobs", {"project_id": "INTEGER NULL"})
    conn.execute("CREATE INDEX IF NOT EXISTS idx_drafts_project ON drafts(company_id, project_id, id DESC)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_video_jobs_project ON video_jobs(company_id, project_id, id DESC)")

    # Seed the existing BlueLedger logo ONLY for its existing company record (never other tenants).
    logo_rel = "assets/brands/blueledger-logo.png"
    logo_file = Path(__file__).resolve().parent / logo_rel
    if logo_file.is_file():
        row = conn.execute(
            "SELECT id FROM companies WHERE LOWER(company_name) LIKE '%blueledger%' ORDER BY id ASC LIMIT 1"
        ).fetchone()
        if row:
            bl_company_id = int(row["id"])
            existing = conn.execute(
                "SELECT id FROM company_brand_assets WHERE company_id = ? AND asset_type = 'logo' AND is_active = 1 LIMIT 1",
                (bl_company_id,),
            ).fetchone()
            if not existing:
                now = _now()
                conn.execute(
                    """
                    INSERT INTO company_brand_assets (
                        company_id, asset_type, label, storage_key, content_type, is_active, created_at, updated_at
                    ) VALUES (?, 'logo', 'Official BlueLedger Logo', ?, 'image/png', 1, ?, ?)
                    """,
                    (bl_company_id, logo_rel, now, now),
                )


def _assert_project_owned(conn: sqlite3.Connection, company_id: int, project_id: int | None) -> None:
    if project_id is None:
        return
    row = conn.execute(
        "SELECT id FROM projects WHERE id = ? AND company_id = ?",
        (int(project_id), int(company_id)),
    ).fetchone()
    if not row:
        raise ValueError(f"Project {project_id} does not belong to company {company_id}.")


def _assert_character_owned(conn: sqlite3.Connection, company_id: int, character_id: int) -> None:
    row = conn.execute(
        "SELECT id FROM characters WHERE id = ? AND company_id = ?",
        (int(character_id), int(company_id)),
    ).fetchone()
    if not row:
        raise ValueError(f"Character {character_id} does not belong to company {company_id}.")


def _assert_version_owned(conn: sqlite3.Connection, company_id: int, character_id: int, version_id: int | None) -> None:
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


def _assert_job_owned(conn: sqlite3.Connection, company_id: int, job_id: int | None) -> None:
    if job_id is None:
        return
    row = conn.execute(
        "SELECT id FROM video_jobs WHERE id = ? AND company_id = ?",
        (int(job_id), int(company_id)),
    ).fetchone()
    if not row:
        raise ValueError(f"Video job {job_id} does not belong to company {company_id}.")


# -- Projects
def create_project(company_id: int, *, name: str, objective: str = "", status: str = "active") -> dict[str, Any]:
    now = _now()
    with session() as conn:
        cur = conn.execute(
            "INSERT INTO projects (company_id, name, objective, status, created_at, updated_at) VALUES (?, ?, ?, ?, ?, ?)",
            (int(company_id), name.strip(), objective.strip(), status, now, now),
        )
        row = conn.execute("SELECT * FROM projects WHERE id = ? AND company_id = ?", (cur.lastrowid, int(company_id))).fetchone()
    return dict(row)


def get_project(project_id: int, company_id: int) -> dict[str, Any] | None:
    with session() as conn:
        row = conn.execute("SELECT * FROM projects WHERE id = ? AND company_id = ?", (int(project_id), int(company_id))).fetchone()
    return dict(row) if row else None


def list_projects(company_id: int, *, status: str | None = None) -> list[dict[str, Any]]:
    with session() as conn:
        if status:
            rows = conn.execute(
                "SELECT * FROM projects WHERE company_id = ? AND status = ? ORDER BY id DESC",
                (int(company_id), status),
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM projects WHERE company_id = ? ORDER BY id DESC", (int(company_id),)).fetchall()
    return [dict(r) for r in rows]


def update_project(project_id: int, company_id: int, **fields: Any) -> bool:
    allowed = {"name", "objective", "status"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if not updates:
        return False
    updates["updated_at"] = _now()
    cols = ", ".join(f"{k} = ?" for k in updates)
    vals = list(updates.values()) + [int(project_id), int(company_id)]
    with session() as conn:
        cur = conn.execute(f"UPDATE projects SET {cols} WHERE id = ? AND company_id = ?", vals)
    return cur.rowcount > 0


def delete_project(project_id: int, company_id: int) -> bool:
    with session() as conn:
        cur = conn.execute("DELETE FROM projects WHERE id = ? AND company_id = ?", (int(project_id), int(company_id)))
    return cur.rowcount > 0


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


def list_brand_assets(company_id: int, *, asset_type: str | None = None) -> list[dict[str, Any]]:
    with session() as conn:
        if asset_type:
            rows = conn.execute(
                "SELECT * FROM company_brand_assets WHERE company_id = ? AND asset_type = ? ORDER BY id DESC",
                (int(company_id), asset_type),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM company_brand_assets WHERE company_id = ? ORDER BY id DESC",
                (int(company_id),),
            ).fetchall()
    return [dict(r) for r in rows]


def delete_brand_asset(asset_id: int, company_id: int) -> bool:
    with session() as conn:
        cur = conn.execute(
            "DELETE FROM company_brand_assets WHERE id = ? AND company_id = ?",
            (int(asset_id), int(company_id)),
        )
    return cur.rowcount > 0


# -- Characters, Versions & Assets
def create_character(
    company_id: int,
    *,
    name: str,
    project_id: int | None = None,
    role: str = "",
    gender: str = "unspecified",
    cultural_context: str = "neutral",
    personality: str = "",
    voice_config: dict[str, Any] | None = None,
    restrictions: dict[str, Any] | None = None,
) -> dict[str, Any]:
    now = _now()
    with session() as conn:
        _assert_project_owned(conn, company_id, project_id)
        cur = conn.execute(
            """
            INSERT INTO characters (
                company_id, project_id, name, role, gender, cultural_context, personality,
                voice_config_json, restrictions_json, status, created_at, updated_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'active', ?, ?)
            """,
            (
                int(company_id),
                project_id,
                name.strip(),
                role,
                gender,
                cultural_context,
                personality,
                json.dumps(voice_config or {}),
                json.dumps(restrictions or {}),
                now,
                now,
            ),
        )
        row = conn.execute("SELECT * FROM characters WHERE id = ? AND company_id = ?", (cur.lastrowid, int(company_id))).fetchone()
    return dict(row)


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


def update_character(character_id: int, company_id: int, **fields: Any) -> bool:
    allowed = {"name", "role", "gender", "cultural_context", "personality", "status", "project_id", "active_version_id"}
    updates = {k: v for k, v in fields.items() if k in allowed}
    if "voice_config" in fields:
        updates["voice_config_json"] = json.dumps(fields["voice_config"] or {})
    if "restrictions" in fields:
        updates["restrictions_json"] = json.dumps(fields["restrictions"] or {})
    if not updates:
        return False
    updates["updated_at"] = _now()
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        if "project_id" in updates:
            _assert_project_owned(conn, company_id, updates["project_id"])
        if "active_version_id" in updates:
            _assert_version_owned(conn, company_id, character_id, updates["active_version_id"])
        cols = ", ".join(f"{k} = ?" for k in updates)
        vals = list(updates.values()) + [int(character_id), int(company_id)]
        cur = conn.execute(f"UPDATE characters SET {cols} WHERE id = ? AND company_id = ?", vals)
    return cur.rowcount > 0


def delete_character(character_id: int, company_id: int) -> bool:
    with session() as conn:
        cur = conn.execute("DELETE FROM characters WHERE id = ? AND company_id = ?", (int(character_id), int(company_id)))
    return cur.rowcount > 0


def create_character_version(
    company_id: int,
    character_id: int,
    *,
    appearance_description: str,
    clothing: dict[str, Any] | None = None,
    accessories: dict[str, Any] | None = None,
    dialogue_style: str = "",
    change_note: str = "",
    approve: bool = False,
) -> dict[str, Any]:
    now = _now()
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        max_v = conn.execute(
            "SELECT COALESCE(MAX(version_number), 0) FROM character_versions WHERE company_id = ? AND character_id = ?",
            (int(company_id), int(character_id)),
        ).fetchone()[0]
        next_v = int(max_v) + 1
        cur = conn.execute(
            """
            INSERT INTO character_versions (
                company_id, character_id, version_number, appearance_description, clothing_json,
                accessories_json, dialogue_style, approved, approved_at, change_note, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                int(company_id),
                int(character_id),
                next_v,
                appearance_description.strip(),
                json.dumps(clothing or {}),
                json.dumps(accessories or {}),
                dialogue_style,
                int(approve),
                now if approve else None,
                change_note,
                now,
            ),
        )
        ver_id = int(cur.lastrowid)
        if approve:
            conn.execute(
                "UPDATE characters SET active_version_id = ?, updated_at = ? WHERE id = ? AND company_id = ?",
                (ver_id, now, int(character_id), int(company_id)),
            )
        row = conn.execute(
            "SELECT * FROM character_versions WHERE id = ? AND company_id = ?",
            (ver_id, int(company_id)),
        ).fetchone()
    return dict(row)


def approve_character_version(company_id: int, character_id: int, version_id: int) -> bool:
    """Approve a version and set characters.active_version_id only if same company AND character."""
    now = _now()
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        _assert_version_owned(conn, company_id, character_id, version_id)
        conn.execute(
            "UPDATE character_versions SET approved = 1, approved_at = ? WHERE id = ? AND character_id = ? AND company_id = ?",
            (now, int(version_id), int(character_id), int(company_id)),
        )
        cur = conn.execute(
            "UPDATE characters SET active_version_id = ?, updated_at = ? WHERE id = ? AND company_id = ?",
            (int(version_id), now, int(character_id), int(company_id)),
        )
    return cur.rowcount > 0


def list_character_versions(company_id: int, character_id: int) -> list[dict[str, Any]]:
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        rows = conn.execute(
            "SELECT * FROM character_versions WHERE company_id = ? AND character_id = ? ORDER BY version_number DESC",
            (int(company_id), int(character_id)),
        ).fetchall()
    return [dict(r) for r in rows]


def add_character_asset(
    company_id: int,
    character_id: int,
    *,
    view_type: str,
    storage_key: str,
    version_id: int | None = None,
    content_type: str = "",
    sha256: str | None = None,
) -> dict[str, Any]:
    now = _now()
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        _assert_version_owned(conn, company_id, character_id, version_id)
        cur = conn.execute(
            """
            INSERT INTO character_assets (
                company_id, character_id, version_id, view_type, storage_key, content_type, sha256, is_active, created_at
            ) VALUES (?, ?, ?, ?, ?, ?, ?, 1, ?)
            """,
            (int(company_id), int(character_id), version_id, view_type, storage_key, content_type, sha256, now),
        )
        row = conn.execute(
            "SELECT * FROM character_assets WHERE id = ? AND company_id = ?",
            (cur.lastrowid, int(company_id)),
        ).fetchone()
    return dict(row)


def list_character_assets(company_id: int, character_id: int) -> list[dict[str, Any]]:
    with session() as conn:
        _assert_character_owned(conn, company_id, character_id)
        rows = conn.execute(
            "SELECT * FROM character_assets WHERE company_id = ? AND character_id = ? AND is_active = 1 ORDER BY id DESC",
            (int(company_id), int(character_id)),
        ).fetchall()
    return [dict(r) for r in rows]


def delete_character_asset(asset_id: int, company_id: int) -> bool:
    with session() as conn:
        cur = conn.execute(
            "DELETE FROM character_assets WHERE id = ? AND company_id = ?",
            (int(asset_id), int(company_id)),
        )
    return cur.rowcount > 0


# -- Creative Memory (Generation > Project > Brand)
def upsert_creative_memory(
    company_id: int,
    *,
    memory_type: str,
    memory_key: str,
    value: Any,
    project_id: int | None = None,
    source: str = "user",
    source_job_id: int | None = None,
    is_approved: bool = False,
    is_locked: bool = False,
) -> dict[str, Any]:
    now = _now()
    val_json = json.dumps(value)
    with session() as conn:
        _assert_project_owned(conn, company_id, project_id)
        _assert_job_owned(conn, company_id, source_job_id)
        if project_id is None:
            existing = conn.execute(
                """
                SELECT id FROM creative_memory
                WHERE company_id = ? AND project_id IS NULL AND memory_type = ? AND memory_key = ?
                """,
                (int(company_id), memory_type, memory_key),
            ).fetchone()
        else:
            existing = conn.execute(
                """
                SELECT id FROM creative_memory
                WHERE company_id = ? AND project_id = ? AND memory_type = ? AND memory_key = ?
                """,
                (int(company_id), int(project_id), memory_type, memory_key),
            ).fetchone()
        if existing:
            mem_id = int(existing["id"])
            conn.execute(
                """
                UPDATE creative_memory
                SET value_json = ?, source = ?, source_job_id = ?, is_approved = ?, is_locked = ?, updated_at = ?
                WHERE id = ? AND company_id = ?
                """,
                (val_json, source, source_job_id, int(is_approved), int(is_locked), now, mem_id, int(company_id)),
            )
        else:
            cur = conn.execute(
                """
                INSERT INTO creative_memory (
                    company_id, project_id, memory_type, memory_key, value_json,
                    source, source_job_id, is_approved, is_locked, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(company_id),
                    project_id,
                    memory_type,
                    memory_key,
                    val_json,
                    source,
                    source_job_id,
                    int(is_approved),
                    int(is_locked),
                    now,
                    now,
                ),
            )
            mem_id = int(cur.lastrowid)
        row = conn.execute("SELECT * FROM creative_memory WHERE id = ? AND company_id = ?", (mem_id, int(company_id))).fetchone()
    return dict(row)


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


def delete_creative_memory(memory_id: int, company_id: int) -> bool:
    with session() as conn:
        cur = conn.execute("DELETE FROM creative_memory WHERE id = ? AND company_id = ?", (int(memory_id), int(company_id)))
    return cur.rowcount > 0


def resolve_effective_memory(
    company_id: int,
    *,
    project_id: int | None = None,
    generation_overrides: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Merge creative memory with strict precedence: Generation > Project > Brand."""
    merged: dict[str, Any] = {}
    for row in list_creative_memory(company_id, project_id=None):
        merged[row["memory_key"]] = json.loads(row["value_json"])
    if project_id is not None:
        for row in list_creative_memory(company_id, project_id=project_id):
            merged[row["memory_key"]] = json.loads(row["value_json"])
    for key, val in (generation_overrides or {}).items():
        merged[key] = val
    return merged


# ---------------------------------------------------------------------------
# Phase 2 Governance: Onboarding, OTP, Packages, Subscriptions, Audit & Usage
# ---------------------------------------------------------------------------

def _migrate_v3_governance(conn: sqlite3.Connection) -> None:
    """Idempotent additive migration for SQLite test/legacy mode (PostroomDB uses Alembic)."""
    added = _add_columns(
        conn,
        "companies",
        {
            "username": "TEXT",
            "contact_number": "TEXT NOT NULL DEFAULT ''",
            "account_type": "TEXT NOT NULL DEFAULT 'company'",
            "otp_verified": "INTEGER NOT NULL DEFAULT 1",
            "otp_verified_at": "TEXT",
            "approval_status": "TEXT NOT NULL DEFAULT 'approved'",
            "approved_by": "INTEGER",
            "approved_at": "TEXT",
            "suspension_reason": "TEXT NOT NULL DEFAULT ''",
            "free_generation_enabled": "INTEGER NOT NULL DEFAULT 1",
            "created_by_admin_id": "INTEGER",
        },
    )
    if added:
        # Grandfather existing accounts safely
        conn.execute(
            "UPDATE companies SET account_type = 'company', otp_verified = 1, "
            "approval_status = 'approved', free_generation_enabled = 1 WHERE approval_status IS NULL OR approval_status = ''"
        )
    conn.executescript(
        """
        CREATE UNIQUE INDEX IF NOT EXISTS idx_companies_username ON companies(username) WHERE username IS NOT NULL;
        CREATE INDEX IF NOT EXISTS idx_companies_approval ON companies(approval_status, created_at);

        CREATE TABLE IF NOT EXISTS otp_challenges (
            id INTEGER PRIMARY KEY,
            target TEXT NOT NULL,
            channel TEXT NOT NULL,
            purpose TEXT NOT NULL DEFAULT 'signup',
            code_hash TEXT NOT NULL,
            attempts INTEGER NOT NULL DEFAULT 0,
            max_attempts INTEGER NOT NULL DEFAULT 5,
            expires_at TEXT NOT NULL,
            verified_at TEXT,
            created_at TEXT NOT NULL
        );
        CREATE INDEX IF NOT EXISTS idx_otp_target_created ON otp_challenges(target, channel, created_at);

        CREATE TABLE IF NOT EXISTS packages (
            id INTEGER PRIMARY KEY,
            code TEXT UNIQUE NOT NULL,
            name TEXT NOT NULL,
            max_platforms INTEGER NOT NULL DEFAULT 1,
            duration_days INTEGER NOT NULL DEFAULT 30,
            allow_free_generation INTEGER NOT NULL DEFAULT 1,
            allow_paid_ai INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS subscriptions (
            id INTEGER PRIMARY KEY,
            company_id INTEGER NOT NULL,
            package_id INTEGER NOT NULL,
            status TEXT NOT NULL DEFAULT 'active',
            starts_at TEXT NOT NULL,
            expires_at TEXT NOT NULL,
            assigned_by INTEGER,
            notes TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (company_id) REFERENCES companies(id),
            FOREIGN KEY (package_id) REFERENCES packages(id)
        );
        CREATE INDEX IF NOT EXISTS idx_subscriptions_company_status ON subscriptions(company_id, status, expires_at);

        CREATE TABLE IF NOT EXISTS subscription_events (
            id INTEGER PRIMARY KEY,
            subscription_id INTEGER NOT NULL,
            company_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            previous_expires_at TEXT,
            new_expires_at TEXT,
            actor_admin_id INTEGER,
            note TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (subscription_id) REFERENCES subscriptions(id),
            FOREIGN KEY (company_id) REFERENCES companies(id)
        );
        CREATE INDEX IF NOT EXISTS idx_sub_events_company ON subscription_events(company_id, created_at);

        CREATE TABLE IF NOT EXISTS admin_notifications (
            id INTEGER PRIMARY KEY,
            company_id INTEGER NOT NULL,
            event_type TEXT NOT NULL,
            message TEXT NOT NULL,
            is_read INTEGER NOT NULL DEFAULT 0,
            resolved_by INTEGER,
            resolved_at TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (company_id) REFERENCES companies(id)
        );
        CREATE INDEX IF NOT EXISTS idx_admin_notif_unread ON admin_notifications(is_read, created_at);

        CREATE TABLE IF NOT EXISTS admin_audit_logs (
            id INTEGER PRIMARY KEY,
            actor_admin_id INTEGER NOT NULL,
            target_company_id INTEGER,
            action TEXT NOT NULL,
            before_json TEXT NOT NULL DEFAULT '{}',
            after_json TEXT NOT NULL DEFAULT '{}',
            ip_address TEXT NOT NULL DEFAULT '',
            created_at TEXT NOT NULL,
            FOREIGN KEY (actor_admin_id) REFERENCES companies(id)
        );
        CREATE INDEX IF NOT EXISTS idx_audit_actor_time ON admin_audit_logs(actor_admin_id, created_at);
        CREATE INDEX IF NOT EXISTS idx_audit_target_time ON admin_audit_logs(target_company_id, created_at);

        CREATE TABLE IF NOT EXISTS usage_events (
            id INTEGER PRIMARY KEY,
            company_id INTEGER NOT NULL,
            resource_type TEXT NOT NULL,
            provider TEXT NOT NULL,
            model TEXT NOT NULL DEFAULT '',
            ref_id INTEGER,
            estimated_cost_usd REAL NOT NULL DEFAULT 0,
            actual_cost_usd REAL,
            status TEXT NOT NULL DEFAULT 'completed',
            created_at TEXT NOT NULL,
            FOREIGN KEY (company_id) REFERENCES companies(id)
        );
        CREATE INDEX IF NOT EXISTS idx_usage_company_time ON usage_events(company_id, created_at);

        CREATE TABLE IF NOT EXISTS worker_control (
            id INTEGER PRIMARY KEY,
            video_worker_paused INTEGER NOT NULL DEFAULT 0,
            paused_by TEXT NOT NULL DEFAULT '',
            paused_at TEXT,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS video_job_submissions (
            id INTEGER PRIMARY KEY,
            job_id INTEGER NOT NULL,
            scene_index INTEGER NOT NULL,
            provider TEXT NOT NULL,
            idempotency_key TEXT NOT NULL,
            provider_request_id TEXT,
            status TEXT NOT NULL,
            local_asset_path TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL,
            FOREIGN KEY (job_id) REFERENCES video_jobs(id)
        );
        CREATE UNIQUE INDEX IF NOT EXISTS idx_vjs_job_scene ON video_job_submissions(job_id, scene_index);
        CREATE UNIQUE INDEX IF NOT EXISTS idx_vjs_idempotency ON video_job_submissions(idempotency_key);
        """
    )
    now = _now()
    if not conn.execute("SELECT 1 FROM worker_control WHERE id = 1").fetchone():
        conn.execute(
            "INSERT INTO worker_control (id, video_worker_paused, paused_by, paused_at, updated_at) VALUES (1, 0, '', NULL, ?)",
            (now,),
        )
    for code, name, max_p, days, allow_free, allow_paid in (
        ("starter", "Starter", 1, 30, 1, 0),
        ("growth", "Growth", 3, 30, 1, 0),
        ("enterprise", "Enterprise", 6, 365, 1, 1),
    ):
        if not conn.execute("SELECT 1 FROM packages WHERE code = ?", (code,)).fetchone():
            conn.execute(
                "INSERT INTO packages (code, name, max_platforms, duration_days, allow_free_generation, allow_paid_ai, is_active, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, 1, ?, ?)",
                (code, name, max_p, days, allow_free, allow_paid, now, now),
            )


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
    pkg = get_package(pid)
    if not pkg:
        raise RuntimeError("Package save failed")
    return pkg


def get_latest_subscription(company_id: int) -> dict[str, Any] | None:
    top_sql = "SELECT TOP (1) s.*, p.code AS package_code, p.name AS package_name, p.max_platforms, p.duration_days, p.allow_free_generation, p.allow_paid_ai FROM subscriptions s JOIN packages p ON s.package_id = p.id WHERE s.company_id = ? ORDER BY s.id DESC" if is_mssql() else "SELECT s.*, p.code AS package_code, p.name AS package_name, p.max_platforms, p.duration_days, p.allow_free_generation, p.allow_paid_ai FROM subscriptions s JOIN packages p ON s.package_id = p.id WHERE s.company_id = ? ORDER BY s.id DESC LIMIT 1"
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
            sql = f"SELECT TOP ({int(limit)}) * FROM subscription_events WHERE company_id = ? ORDER BY id DESC" if is_mssql() else f"SELECT * FROM subscription_events WHERE company_id = ? ORDER BY id DESC LIMIT {int(limit)}"
            rows = conn.execute(sql, (int(company_id),)).fetchall()
        else:
            sql = f"SELECT TOP ({int(limit)}) * FROM subscription_events ORDER BY id DESC" if is_mssql() else f"SELECT * FROM subscription_events ORDER BY id DESC LIMIT {int(limit)}"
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
    sql = (
        "SELECT TOP (1) * FROM otp_challenges WHERE target = ? AND channel = ? AND purpose = ? AND verified_at IS NULL ORDER BY id DESC"
        if is_mssql()
        else "SELECT * FROM otp_challenges WHERE target = ? AND channel = ? AND purpose = ? AND verified_at IS NULL ORDER BY id DESC LIMIT 1"
    )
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
    sql = (
        f"SELECT TOP ({int(limit)}) n.*, c.email, c.company_name FROM admin_notifications n JOIN companies c ON n.company_id = c.id {where} ORDER BY n.id DESC"
        if is_mssql()
        else f"SELECT n.*, c.email, c.company_name FROM admin_notifications n JOIN companies c ON n.company_id = c.id {where} ORDER BY n.id DESC LIMIT {int(limit)}"
    )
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
    sql = (
        f"SELECT TOP ({int(limit)}) l.*, a.email AS actor_email FROM admin_audit_logs l LEFT JOIN companies a ON l.actor_admin_id = a.id ORDER BY l.id DESC"
        if is_mssql()
        else f"SELECT l.*, a.email AS actor_email FROM admin_audit_logs l LEFT JOIN companies a ON l.actor_admin_id = a.id ORDER BY l.id DESC LIMIT {int(limit)}"
    )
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
            sql = f"SELECT TOP ({int(limit)}) * FROM usage_events WHERE company_id = ? ORDER BY id DESC" if is_mssql() else f"SELECT * FROM usage_events WHERE company_id = ? ORDER BY id DESC LIMIT {int(limit)}"
            rows = conn.execute(sql, (int(company_id),)).fetchall()
        else:
            sql = f"SELECT TOP ({int(limit)}) u.*, c.email, c.company_name FROM usage_events u JOIN companies c ON u.company_id = c.id ORDER BY u.id DESC" if is_mssql() else f"SELECT u.*, c.email, c.company_name FROM usage_events u JOIN companies c ON u.company_id = c.id ORDER BY u.id DESC LIMIT {int(limit)}"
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


def _migrate_brand_kits(conn: sqlite3.Connection) -> None:
    if is_mssql():
        return
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS brand_kits (
            company_id INTEGER PRIMARY KEY,
            display_name TEXT NOT NULL DEFAULT '',
            logo_path TEXT,
            logo_light_path TEXT,
            logo_dark_path TEXT,
            primary_colour TEXT NOT NULL DEFAULT '#16325C',
            secondary_colour TEXT NOT NULL DEFAULT '#0F8B8D',
            website TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL DEFAULT '',
            phone TEXT NOT NULL DEFAULT '',
            cta_text TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )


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


def _migrate_phase1_3_tables(conn: sqlite3.Connection) -> None:
    if is_mssql():
        return
    # Alembic is the source of truth: if alembic_version has already run, skip legacy SQLite DDL.
    has_alembic = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
    ).fetchone()
    if has_alembic:
        ver = conn.execute("SELECT version_num FROM alembic_version LIMIT 1").fetchone()
        if ver is not None:
            return
    _add_columns(
        conn,
        "companies",
        {
            "x_mode": "TEXT NOT NULL DEFAULT 'share'",
            "allow_x_links": "INTEGER NOT NULL DEFAULT 1",
            "retention_days": "INTEGER NOT NULL DEFAULT 0",
            "is_internal": "INTEGER NOT NULL DEFAULT 0",
        },
    )
    for tbl in ("drafts", "video_jobs", "video_publications"):
        _add_columns(conn, tbl, {"created_by": "INTEGER"})
    for tbl in ("drafts", "video_jobs"):
        _add_columns(conn, tbl, {"deleted_at": "TEXT"})
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS users (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id INTEGER,
            name TEXT NOT NULL DEFAULT '',
            email TEXT NOT NULL UNIQUE,
            password_hash TEXT NOT NULL,
            role TEXT NOT NULL DEFAULT 'member',
            must_change_password INTEGER NOT NULL DEFAULT 0,
            is_active INTEGER NOT NULL DEFAULT 1,
            failed_logins INTEGER NOT NULL DEFAULT 0,
            locked_until TEXT,
            deleted_at TEXT,
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE SET NULL
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_users_company ON users(company_id)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS content_items (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id INTEGER NOT NULL,
            created_by INTEGER,
            deleted_at TEXT,
            kind TEXT NOT NULL DEFAULT 'video',
            title TEXT NOT NULL DEFAULT '',
            caption TEXT NOT NULL DEFAULT '',
            caption_variants_json TEXT,
            scene_plan_json TEXT,
            settings_json TEXT,
            media_key TEXT,
            thumbnail_key TEXT,
            content_type TEXT,
            size_bytes INTEGER,
            duration_seconds REAL,
            width INTEGER,
            height INTEGER,
            sha256 TEXT,
            status TEXT NOT NULL DEFAULT 'draft',
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ci_company_created ON content_items(company_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_ci_status ON content_items(status)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS publications (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            company_id INTEGER NOT NULL,
            content_item_id INTEGER NOT NULL,
            platform TEXT NOT NULL,
            account_id TEXT NOT NULL DEFAULT '',
            status TEXT NOT NULL DEFAULT 'queued',
            external_post_id TEXT,
            external_url TEXT,
            error_code TEXT,
            error_message TEXT,
            scheduled_at TEXT,
            published_at TEXT,
            created_at TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (company_id) REFERENCES companies(id) ON DELETE CASCADE,
            FOREIGN KEY (content_item_id) REFERENCES content_items(id) ON DELETE CASCADE
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pub_company_created ON publications(company_id, created_at)")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_pub_platform_status ON publications(platform, status)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS background_jobs (
            id TEXT PRIMARY KEY,
            company_id INTEGER NOT NULL,
            job_type TEXT NOT NULL,
            status TEXT NOT NULL DEFAULT 'queued',
            progress_pct INTEGER NOT NULL DEFAULT 0,
            current_step TEXT NOT NULL DEFAULT '',
            payload_json TEXT,
            result_json TEXT,
            logs_json TEXT,
            error_message TEXT,
            created_at TEXT NOT NULL DEFAULT '',
            updated_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_bgj_company_status ON background_jobs(company_id, status)")

    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS audit_logs (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            actor_id INTEGER,
            actor_email TEXT NOT NULL DEFAULT '',
            action TEXT NOT NULL,
            target_type TEXT NOT NULL DEFAULT '',
            target_id TEXT NOT NULL DEFAULT '',
            company_id INTEGER,
            ip_address TEXT NOT NULL DEFAULT '',
            user_agent TEXT NOT NULL DEFAULT '',
            details_json TEXT,
            created_at TEXT NOT NULL DEFAULT ''
        )
        """
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_audit_company_created ON audit_logs(company_id, created_at)")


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
        if is_mssql():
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


def get_content_item(item_id: int, company_id: int | None = None) -> dict[str, Any] | None:
    with session() as conn:
        if company_id is not None:
            row = conn.execute(
                "SELECT * FROM content_items WHERE id = ? AND company_id = ?",
                (int(item_id), int(company_id)),
            ).fetchone()
        else:
            row = conn.execute("SELECT * FROM content_items WHERE id = ?", (int(item_id),)).fetchone()
    return dict(row) if row else None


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
        if is_mssql():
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


def list_publications_for_item(content_item_id: int, company_id: int | None = None) -> list[dict[str, Any]]:
    with session() as conn:
        if company_id is not None:
            rows = conn.execute(
                "SELECT * FROM publications WHERE content_item_id = ? AND company_id = ? ORDER BY id DESC",
                (int(content_item_id), int(company_id)),
            ).fetchall()
        else:
            rows = conn.execute(
                "SELECT * FROM publications WHERE content_item_id = ? ORDER BY id DESC",
                (int(content_item_id),),
            ).fetchall()
    return [dict(r) for r in rows]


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
        if is_mssql():
            sql = (
                f"SELECT ci.* FROM content_items ci WHERE {where_sql} "
                f"ORDER BY ci.created_at DESC, ci.id DESC OFFSET ? ROWS FETCH NEXT ? ROWS ONLY"
            )
            rows = conn.execute(sql, params + [offset, per_page]).fetchall()
        else:
            sql = (
                f"SELECT ci.* FROM content_items ci WHERE {where_sql} "
                f"ORDER BY ci.created_at DESC, ci.id DESC LIMIT ? OFFSET ?"
            )
            rows = conn.execute(sql, params + [per_page, offset]).fetchall()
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
        if is_mssql():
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
        if is_mssql():
            sql = f"SELECT TOP ({int(limit)}) * FROM audit_logs WHERE {where_sql} ORDER BY id DESC"
        else:
            sql = f"SELECT * FROM audit_logs WHERE {where_sql} ORDER BY id DESC LIMIT {int(limit)}"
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
        if is_mssql():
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
        else:
            cur = conn.execute(
                """
                INSERT INTO users (
                    company_id, name, email, password_hash, role,
                    must_change_password, is_active, failed_logins, created_at, updated_at
                ) VALUES (?, ?, ?, ?, ?, ?, 1, 0, ?, ?)
                """,
                (company_id, name, norm_email, password_hash, role, 1 if must_change_password else 0, now, now),
            )
            uid = int(cur.lastrowid)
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


