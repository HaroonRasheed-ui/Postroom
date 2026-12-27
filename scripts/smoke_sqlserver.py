"""Smoke test for the Postroom SQL Server database (run on the machine that has PostroomDB).

    python scripts/smoke_sqlserver.py

Checks, in order:
  1. POSTROOM_DB_URL is set and SQL Server answers.
  2. Alembic is at head (all tables, including licensing / approvals / 2FA from revision 0008).
  3. Every table the app uses exists.
  4. A write round trip on the new tables works (rows are removed again).
Exit code 0 means the database is ready for the demo.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from dotenv import load_dotenv  # noqa: E402

load_dotenv(ROOT / ".env")

import db  # noqa: E402

REQUIRED = [
    "companies", "users", "packages", "subscriptions", "subscription_events", "drafts", "video_jobs",
    "video_assets", "social_connections", "video_publications", "publications", "platform_apps", "admin_notifications", "admin_audit_logs",
    "usage_events", "brand_kits", "content_items", "plan_requests", "content_approvals",
    "client_notifications", "data_access_requests", "two_factor", "license_reminders",
    "credit_wallets", "credit_ledger", "credit_holds", "credit_requests", "client_change_requests", "platform_settings",
]


def main() -> int:
    ok = True
    try:
        db.init_db()
        print("[ok] SQL Server reachable")
    except Exception as exc:  # noqa: BLE001
        print(f"[fail] Cannot reach SQL Server: {exc}")
        return 1

    with db.session() as conn:
        tables = {str(r[0]).lower() for r in conn.execute(
            "SELECT TABLE_NAME FROM INFORMATION_SCHEMA.TABLES WHERE TABLE_TYPE = 'BASE TABLE'").fetchall()}
        try:
            rev = conn.execute("SELECT version_num FROM alembic_version").fetchone()
            print(f"[ok] Alembic revision: {rev[0] if rev else 'none'}")
            if not rev or not str(rev[0]).startswith("0010"):
                print("     Run: alembic upgrade head")
                ok = False
        except Exception as exc:  # noqa: BLE001
            print(f"[fail] alembic_version missing ({exc}). Run: alembic upgrade head")
            ok = False
    missing = [t for t in REQUIRED if t not in tables]
    if missing:
        print(f"[fail] Missing tables: {', '.join(missing)}")
        ok = False
    else:
        print(f"[ok] All {len(REQUIRED)} required tables exist")

    if not missing:
        try:
            from services import governance as gov

            with db.session() as conn:
                row = conn.execute("SELECT TOP (1) id FROM companies ORDER BY id").fetchone()
            if row:
                cid = int(row[0])
                nid = gov.notify_client(cid, "smoke", "Smoke test", "Created by scripts/smoke_sqlserver.py")
                count = gov.unread_client_count(cid)
                with db.session() as conn:
                    conn.execute("DELETE FROM client_notifications WHERE id = ?", (nid,))
                print(f"[ok] Write round trip on client_notifications (id {nid}, unread seen {count})")
                lic = gov.license_summary(cid)
                print(f"[ok] License read for company {cid}: {lic.get('status')}")
                print(f"[ok] 2FA table readable: {gov.two_factor_status('company', cid)}")
            else:
                print("[skip] No companies yet: write test skipped")
        except Exception as exc:  # noqa: BLE001
            print(f"[fail] Round trip failed: {exc}")
            ok = False

    print("READY" if ok else "NOT READY")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
