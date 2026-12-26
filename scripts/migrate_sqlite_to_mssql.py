"""Idempotent SQLite -> Microsoft SQL Server (PostroomDB) data migration tool.

Reads the source SQLite database strictly in read-only URI mode (never modifies ``.data/app.db``),
preserves exact primary-key IDs via ``SET IDENTITY_INSERT ... ON``, reseeds identity counters,
grandfathers all existing ``companies`` records, and verifies row-count parity for all 17 tables.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
import sys
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import sqlalchemy as sa

# Ensure repo root is importable when invoked as `python scripts/migrate_sqlite_to_mssql.py`
_REPO_ROOT = Path(__file__).resolve().parent.parent
if str(_REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(_REPO_ROOT))

from db_engine import create_postroom_engine, resolve_database_url
from db_models import metadata

# Foreign-key safe insertion order for the 17 existing tables
EXISTING_TABLES_ORDER: tuple[str, ...] = (
    "companies",
    "projects",
    "company_brand_assets",
    "characters",
    "character_versions",
    "character_assets",
    "drafts",
    "video_jobs",
    "creative_memory",
    "video_assets",
    "video_publications",
    "linkedin_connections",
    "social_connections",
    "platform_apps",
    "oauth_pending",
    "oauth_states",
    "password_reset_tokens",
)

_IDENTITY_TABLES: set[str] = {
    "companies",
    "projects",
    "company_brand_assets",
    "creative_memory",
    "characters",
    "character_versions",
    "character_assets",
    "drafts",
    "video_jobs",
    "video_assets",
    "video_publications",
    "social_connections",
}


def _parse_dt(val: Any) -> datetime | None:
    if val is None or val == "":
        return None
    if isinstance(val, datetime):
        return val.astimezone(timezone.utc).replace(tzinfo=None) if val.tzinfo else val
    s = str(val).strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.fromisoformat(s)
        return dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt
    except ValueError:
        for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
            try:
                return datetime.strptime(s, fmt)
            except ValueError:
                pass
        return datetime.now(timezone.utc).replace(tzinfo=None)


def _convert_row(table: sa.Table, src_row: dict[str, Any]) -> dict[str, Any]:
    out: dict[str, Any] = {}
    for col in table.columns:
        name = col.name
        if name in src_row:
            val = src_row[name]
            if isinstance(col.type, sa.DateTime):
                val = _parse_dt(val)
            elif isinstance(col.type, sa.Boolean):
                val = bool(int(val)) if val is not None and val != "" else False
            elif isinstance(col.type, sa.Numeric):
                val = float(val) if val is not None and val != "" else (0.0 if not col.nullable else None)
            out[name] = val
        elif table.name == "companies":
            # Grandfather existing companies rows safely
            if name == "account_type":
                out[name] = "company"
            elif name == "otp_verified":
                out[name] = True
            elif name == "otp_verified_at":
                out[name] = _parse_dt(src_row.get("created_at"))
            elif name == "approval_status":
                out[name] = "approved"
            elif name == "approved_at":
                out[name] = _parse_dt(src_row.get("created_at"))
            elif name == "free_generation_enabled":
                out[name] = True
            elif name in ("contact_number", "suspension_reason"):
                out[name] = ""
    return out


def migrate_sqlite_to_mssql(sqlite_path: Path, mssql_url: str) -> dict[str, tuple[int, int]]:
    if not sqlite_path.is_file():
        raise FileNotFoundError(f"SQLite source not found: {sqlite_path}")
    sconn = sqlite3.connect(f"file:{sqlite_path.as_posix()}?mode=ro", uri=True)
    sconn.row_factory = sqlite3.Row
    engine = create_postroom_engine(mssql_url)
    results: dict[str, tuple[int, int]] = {}
    try:
        with engine.begin() as mconn:
            for tname in EXISTING_TABLES_ORDER:
                table = metadata.tables[tname]
                rows = [dict(r) for r in sconn.execute(f"SELECT * FROM {tname}").fetchall()]
                src_count = len(rows)
                existing_count = int(mconn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one())
                if existing_count > 0:
                    results[tname] = (src_count, existing_count)
                    continue
                if rows:
                    payload = [_convert_row(table, r) for r in rows]
                    if tname in _IDENTITY_TABLES:
                        mconn.execute(sa.text(f"SET IDENTITY_INSERT dbo.{tname} ON"))
                    try:
                        mconn.execute(table.insert(), payload)
                    finally:
                        if tname in _IDENTITY_TABLES:
                            mconn.execute(sa.text(f"SET IDENTITY_INSERT dbo.{tname} OFF"))
                            max_id = int(mconn.execute(sa.text(f"SELECT ISNULL(MAX(id), 0) FROM dbo.{tname}")).scalar_one())
                            if max_id > 0:
                                mconn.execute(sa.text(f"DBCC CHECKIDENT ('dbo.{tname}', RESEED, {max_id})"))
                dst_count = int(mconn.execute(sa.select(sa.func.count()).select_from(table)).scalar_one())
                results[tname] = (src_count, dst_count)
    finally:
        sconn.close()
        engine.dispose()
    return results


def main() -> int:
    parser = argparse.ArgumentParser(description="Migrate SQLite .data/app.db (read-only) to PostroomDB")
    parser.add_argument("--sqlite", default=str(_REPO_ROOT / ".data" / "app.db"))
    parser.add_argument("--url", default="")
    args = parser.parse_args()
    url = resolve_database_url(args.url or None)
    if not url:
        print("ERROR: Set POSTROOM_DB_URL or pass --url", file=sys.stderr)
        return 1
    res = migrate_sqlite_to_mssql(Path(args.sqlite), url)
    mismatch = False
    for tname, (src, dst) in res.items():
        status = "OK" if src == dst else "MISMATCH"
        if src != dst:
            mismatch = True
        print(f"{tname:<24} sqlite={src:<5} mssql={dst:<5} [{status}]")
    return 1 if mismatch else 0


if __name__ == "__main__":
    raise SystemExit(main())
