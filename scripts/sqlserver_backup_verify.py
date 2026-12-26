"""SQL Server backup, restore verification, and LSN-chain retention evaluation.

Supports:
- Separate full-backup restore verification (both scheduled and COPY_ONLY).
- Separate transaction-log chain restore verification with overlapping LSN coverage
  and recovery-fork compatibility checks (first_recovery_fork_guid, last_recovery_fork_guid, fork_point_lsn).
- Exception-safe cleanup that verifies sys.databases before removing physical MDF/LDF files
  and never masks the primary exception.
- Dry-run LSN-chain retention evaluation via msdb.dbo.backupset.
"""

from __future__ import annotations

import argparse
from datetime import datetime, timezone
from pathlib import Path
import re
from typing import Any


def sql_literal(val: str) -> str:
    return "N'" + str(val).replace("'", "''") + "'"


def validate_identifier(name: str) -> str:
    if not re.fullmatch(r"[A-Za-z0-9_]+", name):
        raise ValueError(f"Unsafe SQL identifier: {name!r}")
    return name


def get_filelist(cur: Any, bak_path: Path) -> list[tuple[str, str]]:
    cur.execute(f"RESTORE FILELISTONLY FROM DISK = {sql_literal(str(bak_path))}")
    cols = [c[0] for c in cur.description]
    idx_logical = cols.index("LogicalName")
    idx_type = cols.index("Type")
    return [(row[idx_logical], row[idx_type]) for row in cur.fetchall()]


def get_header(cur: Any, path: Path) -> dict[str, Any]:
    cur.execute(f"RESTORE HEADERONLY FROM DISK = {sql_literal(str(path))}")
    cols = [c[0] for c in cur.description]
    row = cur.fetchone()
    if row is None:
        raise RuntimeError(f"RESTORE HEADERONLY returned no rows for {path}")
    return dict(zip(cols, row))


def cleanup_database(cur: Any, db_name: str, physical_files: tuple[Path, ...] = ()) -> None:
    """Drop test database, confirm absence in sys.databases, then unlink physical files."""
    ident = validate_identifier(db_name)
    cur.execute(
        f"""
        IF DB_ID({sql_literal(ident)}) IS NOT NULL
        BEGIN
            ALTER DATABASE [{ident}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE;
            DROP DATABASE [{ident}];
        END
        """
    )
    cur.execute("SELECT database_id FROM sys.databases WHERE name = ?", (ident,))
    if cur.fetchone() is not None:
        raise RuntimeError(f"Database {ident} still exists in sys.databases after DROP; preserving physical files.")

    for fpath in physical_files:
        if fpath.exists():
            fpath.unlink()


def validate_log_chain(full_hdr: dict[str, Any], trn_hdrs: list[tuple[Path, dict[str, Any]]]) -> list[dict[str, Any]]:
    """Validate that ordered .trn backups cover and advance the recovery position on a compatible fork.

    Note: Overlapping LSN ranges (first_lsn <= current_lsn < last_lsn) are valid in SQL Server.
    COPY_ONLY full backups (is_copy_only = 1) are valid restore starting points.
    """
    current_lsn = int(full_hdr["CheckpointLSN"])
    current_fork = str(full_hdr["RecoveryForkID"])
    ordered = sorted(trn_hdrs, key=lambda item: (int(item[1]["FirstLSN"]), int(item[1]["LastLSN"])))
    trace: list[dict[str, Any]] = []
    for path, hdr in ordered:
        first_lsn = int(hdr["FirstLSN"])
        last_lsn = int(hdr["LastLSN"])
        first_fork = str(hdr.get("FirstRecoveryForkID") or hdr["RecoveryForkID"])
        last_fork = str(hdr.get("LastRecoveryForkID") or hdr["RecoveryForkID"])
        fork_point_lsn = hdr.get("ForkPointLSN")
        if first_fork != current_fork:
            if not (fork_point_lsn is not None and int(fork_point_lsn) <= current_lsn):
                raise RuntimeError(
                    f"Recovery fork mismatch on {path.name}: expected {current_fork}, got {first_fork}"
                )
        if not (first_lsn <= current_lsn < last_lsn):
            raise RuntimeError(
                f"LSN gap or non-advancing log on {path.name}: current={current_lsn}, range=[{first_lsn}, {last_lsn}]"
            )
        trace.append(
            {
                "file": path.name,
                "first_lsn": first_lsn,
                "last_lsn": last_lsn,
                "first_recovery_fork_guid": first_fork,
                "last_recovery_fork_guid": last_fork,
                "fork_point_lsn": int(fork_point_lsn) if fork_point_lsn is not None else None,
            }
        )
        current_lsn = last_lsn
        current_fork = last_fork
    return trace


def test_full_backup_restore(conn: Any, bak_path: Path, data_dir: Path, test_db: str) -> dict[str, Any]:
    """Restore a single full backup (.bak, scheduled or COPY_ONLY) and run DBCC CHECKDB."""
    primary_exc: BaseException | None = None
    cleanup_errors: list[str] = []
    ident = validate_identifier(test_db)
    created_files: list[Path] = []
    try:
        cur = conn.cursor()
        header = get_header(cur, bak_path)
        files = get_filelist(cur, bak_path)
        moves = []
        for logical_name, ftype in files:
            ext = ".mdf" if ftype == "D" else "_log.ldf"
            target = data_dir / f"{ident}{ext}"
            created_files.append(target)
            moves.append(f"MOVE {sql_literal(logical_name)} TO {sql_literal(str(target))}")
        cur.execute(
            f"RESTORE DATABASE [{ident}] FROM DISK = {sql_literal(str(bak_path))} "
            f"WITH {', '.join(moves)}, RECOVERY, REPLACE"
        )
        while cur.nextset():
            pass
        cur.execute(f"DBCC CHECKDB ([{ident}]) WITH NO_INFOMSGS, ALL_ERRORMSGS")
        while cur.nextset():
            pass
        return {
            "test_db": ident,
            "is_copy_only": bool(header["IsCopyOnly"]),
            "checkpoint_lsn": int(header["CheckpointLSN"]),
            "recovery_fork_id": str(header["RecoveryForkID"]),
        }
    except BaseException as exc:
        primary_exc = exc
        raise
    finally:
        try:
            cur2 = conn.cursor()
            cleanup_database(cur2, ident, tuple(created_files))
            cur2.close()
        except BaseException as c_exc:
            cleanup_errors.append(repr(c_exc))
        if cleanup_errors:
            if primary_exc is not None:
                raise RuntimeError(
                    f"Full restore failed ({primary_exc!r}); cleanup also failed: {cleanup_errors}"
                ) from primary_exc
            raise RuntimeError(f"Full restore succeeded but cleanup failed: {cleanup_errors}")


def test_log_chain_restore(
    conn: Any,
    full_bak: Path,
    trn_paths: list[Path],
    data_dir: Path,
    test_db: str,
) -> dict[str, Any]:
    """Validate LSN/fork chain, restore full WITH NORECOVERY + ordered .trn logs, and run DBCC CHECKDB."""
    primary_exc: BaseException | None = None
    cleanup_errors: list[str] = []
    ident = validate_identifier(test_db)
    created_files: list[Path] = []
    try:
        cur = conn.cursor()
        full_hdr = get_header(cur, full_bak)
        trn_hdrs = [(p, get_header(cur, p)) for p in trn_paths]
        trace = validate_log_chain(full_hdr, trn_hdrs)
        files = get_filelist(cur, full_bak)
        moves = []
        for logical_name, ftype in files:
            ext = ".mdf" if ftype == "D" else "_log.ldf"
            target = data_dir / f"{ident}{ext}"
            created_files.append(target)
            moves.append(f"MOVE {sql_literal(logical_name)} TO {sql_literal(str(target))}")
        cur.execute(
            f"RESTORE DATABASE [{ident}] FROM DISK = {sql_literal(str(full_bak))} "
            f"WITH {', '.join(moves)}, NORECOVERY, REPLACE"
        )
        while cur.nextset():
            pass
        for p in trn_paths:
            cur.execute(f"RESTORE LOG [{ident}] FROM DISK = {sql_literal(str(p))} WITH NORECOVERY")
            while cur.nextset():
                pass
        cur.execute(f"RESTORE DATABASE [{ident}] WITH RECOVERY")
        while cur.nextset():
            pass
        cur.execute(f"DBCC CHECKDB ([{ident}]) WITH NO_INFOMSGS, ALL_ERRORMSGS")
        while cur.nextset():
            pass
        return {"test_db": ident, "lsn_trace": trace}
    except BaseException as exc:
        primary_exc = exc
        raise
    finally:
        try:
            cur2 = conn.cursor()
            cleanup_database(cur2, ident, tuple(created_files))
            cur2.close()
        except BaseException as c_exc:
            cleanup_errors.append(repr(c_exc))
        if cleanup_errors:
            if primary_exc is not None:
                raise RuntimeError(
                    f"Log-chain restore failed ({primary_exc!r}); cleanup also failed: {cleanup_errors}"
                ) from primary_exc
            raise RuntimeError(f"Log-chain restore succeeded but cleanup failed: {cleanup_errors}")


def evaluate_retention_dry_run(conn: Any, database_name: str, keep_full_count: int = 2) -> dict[str, Any]:
    """Evaluate which .trn backups are required vs. safely prunable using msdb.dbo.backupset (never deletes)."""
    cur = conn.cursor()
    cur.execute(
        """
        SELECT
            bs.backup_set_id,
            bs.type,
            bs.is_copy_only,
            bs.first_lsn,
            bs.last_lsn,
            bs.checkpoint_lsn,
            bs.first_recovery_fork_guid,
            bs.last_recovery_fork_guid,
            bs.fork_point_lsn,
            bs.backup_finish_date,
            bmf.physical_device_name
        FROM msdb.dbo.backupset bs
        JOIN msdb.dbo.backupmediafamily bmf ON bs.media_set_id = bmf.media_set_id
        WHERE bs.database_name = ?
        ORDER BY bs.backup_set_id ASC
        """,
        (database_name,),
    )
    cols = [c[0] for c in cur.description]
    rows = [dict(zip(cols, r)) for r in cur.fetchall()]
    scheduled_fulls = [r for r in rows if r["type"] == "D" and not r["is_copy_only"]]
    retained_fulls = scheduled_fulls[-keep_full_count:] if scheduled_fulls else []
    required_paths: set[str] = {str(r["physical_device_name"]) for r in retained_fulls}
    logs = [r for r in rows if r["type"] == "L"]
    for full in retained_fulls:
        cur_lsn = int(full["checkpoint_lsn"])
        cur_fork = str(full["last_recovery_fork_guid"])
        for lg in logs:
            f_lsn = int(lg["first_lsn"])
            l_lsn = int(lg["last_lsn"])
            f_fork = str(lg["first_recovery_fork_guid"])
            l_fork = str(lg["last_recovery_fork_guid"])
            fp_lsn = lg.get("fork_point_lsn")
            fork_ok = f_fork == cur_fork or (fp_lsn is not None and int(fp_lsn) <= cur_lsn)
            if fork_ok and f_lsn <= cur_lsn < l_lsn:
                required_paths.add(str(lg["physical_device_name"]))
                cur_lsn = l_lsn
                cur_fork = l_fork
    prunable = [
        str(r["physical_device_name"])
        for r in logs
        if str(r["physical_device_name"]) not in required_paths
        and retained_fulls
        and r["backup_finish_date"] < retained_fulls[0]["backup_finish_date"]
    ]
    return {
        "database_name": database_name,
        "retained_full_count": len(retained_fulls),
        "required_files": sorted(required_paths),
        "prunable_candidates_dry_run": sorted(set(prunable)),
    }


def create_full_backup(conn: Any, database_name: str, backup_dir: Path, *, copy_only: bool = False) -> Path:
    """Create a timestamped full backup with CHECKSUM and RESTORE VERIFYONLY."""
    ident = validate_identifier(database_name)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    suffix = "_copy" if copy_only else ""
    bak_path = backup_dir / f"{ident}_{stamp}{suffix}.bak"
    copy_clause = "COPY_ONLY, " if copy_only else ""
    cur = conn.cursor()
    cur.execute(
        f"BACKUP DATABASE [{ident}] TO DISK = {sql_literal(str(bak_path))} WITH {copy_clause}CHECKSUM, INIT"
    )
    while cur.nextset():
        pass
    cur.execute(f"RESTORE VERIFYONLY FROM DISK = {sql_literal(str(bak_path))} WITH CHECKSUM")
    while cur.nextset():
        pass
    return bak_path


def create_log_backup(conn: Any, database_name: str, backup_dir: Path) -> Path:
    """Create a unique timestamped transaction-log backup (.trn) with CHECKSUM and RESTORE VERIFYONLY."""
    ident = validate_identifier(database_name)
    backup_dir.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    trn_path = backup_dir / f"{ident}_{stamp}.trn"
    cur = conn.cursor()
    cur.execute(
        f"BACKUP LOG [{ident}] TO DISK = {sql_literal(str(trn_path))} WITH CHECKSUM, NOINIT"
    )
    while cur.nextset():
        pass
    cur.execute(f"RESTORE VERIFYONLY FROM DISK = {sql_literal(str(trn_path))} WITH CHECKSUM")
    while cur.nextset():
        pass
    return trn_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="SQL Server Backup/Restore & Retention Verification")
    parser.add_argument("--odbc-conn", required=True, help="ODBC connection string")
    parser.add_argument("--database", default="PostroomDB", help="Target database")
    parser.add_argument(
        "--action",
        default="retention-dry-run",
        choices=("retention-dry-run", "backup-full", "backup-log", "full-restore-test", "log-chain-test"),
        help="Operation to perform",
    )
    parser.add_argument("--backup-dir", default="", help="Directory for new .bak/.trn files")
    parser.add_argument("--bak-file", default="", help="Full .bak file for restore test")
    parser.add_argument("--trn-files", nargs="*", default=[], help="Ordered .trn files for log-chain restore test")
    parser.add_argument("--data-dir", default="", help="SQL Server DATA directory for disposable restore test")
    parser.add_argument("--copy-only", action="store_true", help="Take a COPY_ONLY full backup")
    parser.add_argument("--keep-full", type=int, default=2, help="Number of scheduled full backups to retain")
    parser.add_argument("--dry-run", action="store_true", help="Evaluate retention without deleting")
    args = parser.parse_args(argv)
    import pyodbc

    stamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
    with pyodbc.connect(args.odbc_conn, autocommit=True, timeout=30) as conn:
        if args.action == "retention-dry-run":
            print(evaluate_retention_dry_run(conn, args.database, keep_full_count=args.keep_full))
        elif args.action == "backup-full":
            if not args.backup_dir:
                raise ValueError("--backup-dir is required for backup-full")
            print(str(create_full_backup(conn, args.database, Path(args.backup_dir), copy_only=args.copy_only)))
        elif args.action == "backup-log":
            if not args.backup_dir:
                raise ValueError("--backup-dir is required for backup-log")
            print(str(create_log_backup(conn, args.database, Path(args.backup_dir))))
        elif args.action == "full-restore-test":
            if not args.bak_file or not args.data_dir:
                raise ValueError("--bak-file and --data-dir are required for full-restore-test")
            print(test_full_backup_restore(conn, Path(args.bak_file), Path(args.data_dir), f"{args.database}_RestoreFull_{stamp}"))
        elif args.action == "log-chain-test":
            if not args.bak_file or not args.trn_files or not args.data_dir:
                raise ValueError("--bak-file, --trn-files, and --data-dir are required for log-chain-test")
            print(
                test_log_chain_restore(
                    conn,
                    Path(args.bak_file),
                    [Path(p) for p in args.trn_files],
                    Path(args.data_dir),
                    f"{args.database}_RestoreChain_{stamp}",
                )
            )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
