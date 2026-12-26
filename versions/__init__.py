"""In-code version control and database schema version registry for Postroom.

Single source of truth: ``versions/manifest.json``.

Usage:
    from versions import CURRENT_VERSION, CURRENT_SCHEMA_VERSION, list_versions, get_db_version_status
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

VERSIONS_DIR = Path(__file__).resolve().parent
REPO_ROOT = VERSIONS_DIR.parent
MANIFEST_PATH = VERSIONS_DIR / "manifest.json"


def load_manifest() -> dict[str, Any]:
    return json.loads(MANIFEST_PATH.read_text(encoding="utf-8"))


_MANIFEST = load_manifest()
CURRENT_VERSION: str = str(_MANIFEST.get("current_released_version", "0.0.0"))
PENDING_VERSION: str = str(_MANIFEST.get("pending_version", ""))
CURRENT_SCHEMA_VERSION: int = int(_MANIFEST.get("latest_schema_version", 0))


def list_versions() -> list[dict[str, Any]]:
    return list(load_manifest().get("versions", []))


def get_version(version: str) -> dict[str, Any] | None:
    target = (version or "").strip().lstrip("vV")
    for entry in list_versions():
        if str(entry.get("version", "")).lstrip("vV") == target:
            return entry
    return None


def get_db_version_status(db_path: Path | str | None = None) -> dict[str, Any]:
    """Read-only inspection of the SQL Server database (PostroomDB) against ``versions/manifest.json``.
    ``db_path`` is accepted for backward compatibility and ignored."""
    try:
        import db as _db

        with _db.session() as conn:
            tables = sorted(
                str(r[0]) for r in conn.execute(
                    "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE = 'BASE TABLE'"
                ).fetchall()
            )
            try:
                row = conn.execute("SELECT version_num FROM alembic_version").fetchone()
                alembic_rev = str(row[0]) if row else None
            except Exception:  # noqa: BLE001
                alembic_rev = None
    except Exception as exc:  # noqa: BLE001
        return {
            "exists": False,
            "db_path": "SQL Server (POSTROOM_DB_URL)",
            "error": str(exc),
            "user_version": None,
            "expected_schema_version": CURRENT_SCHEMA_VERSION,
            "detected_app_version": None,
            "tables": [],
            "missing_tables": [],
            "up_to_date": False,
        }
    user_version = alembic_rev

    table_set = set(tables)
    expected_tables: set[str] = set()
    detected_version = "0.0.0"
    for entry in list_versions():
        added = set(entry.get("db_tables_added") or [])
        if added and added.issubset(table_set):
            detected_version = str(entry["version"])
        elif not added and detected_version != "0.0.0":
            # Schema-unchanged release following the detected table milestone
            continue
        expected_tables.update(added)

    missing_tables = sorted(expected_tables - table_set)
    return {
        "exists": True,
        "db_path": "SQL Server (POSTROOM_DB_URL)",
        "user_version": user_version,
        "expected_schema_version": CURRENT_SCHEMA_VERSION,
        "detected_schema_milestone": detected_version,
        "tables": tables,
        "missing_tables": missing_tables,
        "up_to_date": len(missing_tables) == 0,
    }


__all__ = [
    "CURRENT_SCHEMA_VERSION",
    "CURRENT_VERSION",
    "MANIFEST_PATH",
    "PENDING_VERSION",
    "REPO_ROOT",
    "VERSIONS_DIR",
    "get_db_version_status",
    "get_version",
    "list_versions",
    "load_manifest",
]
