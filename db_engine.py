"""Centralized SQLAlchemy database engine, session management, and SQL Server utilities.

Supports both:
- Microsoft SQL Server (``mssql+pyodbc://...``) for ``PostroomDB``
- SQLite (default fallback when ``POSTROOM_DB_URL`` / ``DATABASE_URL`` is unset)

Never modifies ``.env`` or ``.data/app.db`` implicitly.
"""

from __future__ import annotations

import logging
import os
import random
import time
import urllib.parse
from contextlib import contextmanager
from typing import Any, Callable, Iterator, TypeVar

import sqlalchemy as sa
from sqlalchemy import event
from sqlalchemy.engine import Engine
from sqlalchemy.orm import Session, sessionmaker

logger = logging.getLogger("postroom.db_engine")

T = TypeVar("T")

_DEADLOCK_SQLSTATES = {"40001"}
_TRANSIENT_MSSQL_CODES = {1205, 1222}


def resolve_database_url(explicit_url: str | None = None) -> str:
    """Resolve database URL from explicit argument or environment variables."""
    if explicit_url:
        return explicit_url.strip()
    env_url = (os.getenv("POSTROOM_DB_URL") or os.getenv("DATABASE_URL") or "").strip()
    if env_url:
        return env_url
    odbc_conn = (os.getenv("POSTROOM_MSSQL_ODBC") or "").strip()
    if odbc_conn:
        return "mssql+pyodbc:///?odbc_connect=" + urllib.parse.quote_plus(odbc_conn)
    return ""


def is_mssql_url(url: str) -> bool:
    return (url or "").lower().startswith("mssql")


def build_mssql_url(
    *,
    server: str = "localhost",
    database: str = "PostroomDB",
    driver: str = "ODBC Driver 17 for SQL Server",
    trusted_connection: bool = True,
    username: str = "",
    password: str = "",
    encrypt: str = "yes",
    trust_server_certificate: str = "yes",
) -> str:
    """Build a safe SQLAlchemy ``mssql+pyodbc`` URL using ``odbc_connect`` quoting."""
    parts = [
        f"DRIVER={{{driver}}}",
        f"SERVER={server}",
        f"DATABASE={database}",
        f"Encrypt={encrypt}",
        f"TrustServerCertificate={trust_server_certificate}",
    ]
    if trusted_connection:
        parts.append("Trusted_Connection=yes")
    else:
        parts.append(f"UID={username}")
        parts.append(f"PWD={password}")
    return "mssql+pyodbc:///?odbc_connect=" + urllib.parse.quote_plus(";".join(parts))


def create_postroom_engine(url: str) -> Engine:
    """Create a configured SQLAlchemy Engine for SQL Server or SQLite."""
    if is_mssql_url(url):
        engine = sa.create_engine(
            url,
            pool_size=int(os.getenv("DB_POOL_SIZE", "10")),
            max_overflow=int(os.getenv("DB_MAX_OVERFLOW", "10")),
            pool_pre_ping=True,
            pool_recycle=1800,
            fast_executemany=True,
            future=True,
        )

        @event.listens_for(engine, "connect")
        def _on_mssql_connect(dbapi_conn: Any, _conn_rec: Any) -> None:
            cur = dbapi_conn.cursor()
            try:
                cur.execute("SET LOCK_TIMEOUT 10000")
            finally:
                cur.close()

        return engine

    engine = sa.create_engine(
        url,
        connect_args={"check_same_thread": False, "timeout": 30},
        future=True,
    )

    @event.listens_for(engine, "connect")
    def _on_sqlite_connect(dbapi_conn: Any, _conn_rec: Any) -> None:
        cur = dbapi_conn.cursor()
        try:
            cur.execute("PRAGMA foreign_keys = ON")
            cur.execute("PRAGMA busy_timeout = 5000")
        finally:
            cur.close()

    return engine


def make_session_factory(engine: Engine) -> sessionmaker[Session]:
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, expire_on_commit=False, future=True)


@contextmanager
def session_scope(factory: sessionmaker[Session]) -> Iterator[Session]:
    session = factory()
    try:
        yield session
        session.commit()
    except Exception:
        session.rollback()
        raise
    finally:
        session.close()


def _is_transient_db_error(exc: Exception) -> bool:
    orig = getattr(exc, "orig", exc)
    args = getattr(orig, "args", ())
    for arg in args:
        s = str(arg)
        if any(code in s for code in _DEADLOCK_SQLSTATES) or any(f"({c})" in s or f" {c} " in s for c in _TRANSIENT_MSSQL_CODES):
            return True
    msg = str(exc).lower()
    return "deadlock" in msg or "lock request time out" in msg


def run_with_deadlock_retry(fn: Callable[[], T], *, max_attempts: int = 3, base_delay: float = 0.05) -> T:
    """Retry transient SQL Server deadlock (1205 / 40001) or lock timeout (1222) errors."""
    attempt = 0
    while True:
        attempt += 1
        try:
            return fn()
        except Exception as exc:
            if attempt >= max_attempts or not _is_transient_db_error(exc):
                raise
            delay = base_delay * (2 ** (attempt - 1)) + random.uniform(0.0, 0.03)
            logger.warning("Transient DB lock/deadlock on attempt %d/%d; retrying in %.3fs: %s", attempt, max_attempts, delay, exc)
            time.sleep(delay)


class CompatRow(dict):
    """Row supporting both dict key lookup (``row['id']``) and positional indexing (``row[0]``).

    Normalizes SQL Server ``Decimal`` -> ``float`` and naive UTC ``datetime`` -> ISO-8601 string
    so FastAPI ``JSONResponse`` and existing SQLite-era callers behave identically.
    """

    def __init__(self, columns: list[str], values: tuple[Any, ...]) -> None:
        from datetime import datetime, timezone
        from decimal import Decimal

        norm: list[Any] = []
        for v in values:
            if isinstance(v, Decimal):
                norm.append(float(v))
            elif isinstance(v, datetime):
                dt = v.replace(tzinfo=timezone.utc) if v.tzinfo is None else v.astimezone(timezone.utc)
                norm.append(dt.isoformat())
            else:
                norm.append(v)
        super().__init__(zip(columns, norm))
        self._values = tuple(norm)

    def __getitem__(self, key: Any) -> Any:
        if isinstance(key, int):
            return self._values[key]
        return super().__getitem__(key)


class _CompatCursor:
    def __init__(self, raw_cursor: Any, *, lastrowid: int | None = None) -> None:
        self._cur = raw_cursor
        self.lastrowid = lastrowid if lastrowid is not None else getattr(raw_cursor, "lastrowid", None)
        self.rowcount = getattr(raw_cursor, "rowcount", -1)
        self._cols = [d[0] for d in raw_cursor.description] if getattr(raw_cursor, "description", None) else []

    def fetchone(self) -> CompatRow | None:
        r = self._cur.fetchone()
        return CompatRow(self._cols, tuple(r)) if r is not None else None

    def fetchall(self) -> list[CompatRow]:
        return [CompatRow(self._cols, tuple(r)) for r in self._cur.fetchall()]


def _adapt_sqlite_sql_to_mssql(sql: str) -> str:
    """Translate minor SQLite-isms (LIMIT, datetime('now', ...)) when running on SQL Server."""
    import re

    out = sql.strip()
    # Translate datetime('now') -> SYSUTCDATETIME()
    out = re.sub(r"datetime\(\s*'now'\s*\)", "SYSUTCDATETIME()", out, flags=re.IGNORECASE)
    # Translate datetime('now', '-300 seconds') -> DATEADD(SECOND, -300, SYSUTCDATETIME())
    out = re.sub(
        r"datetime\(\s*'now'\s*,\s*\?\s*\)",
        "DATEADD(SECOND, TRY_CAST(REPLACE(?, ' seconds', '') AS INT), SYSUTCDATETIME())",
        out,
        flags=re.IGNORECASE,
    )
    # Translate trailing LIMIT N / LIMIT ? without reordering '?' parameters:
    # SQL Server 2012+ supports OFFSET 0 ROWS FETCH NEXT <n> ROWS ONLY after ORDER BY.
    m = re.match(r"^(.+?)\s+LIMIT\s+(\?|\d+)\s*;?\s*$", out, flags=re.IGNORECASE | re.DOTALL)
    if m:
        body, lim = m.group(1), m.group(2)
        if re.search(r"\bORDER\s+BY\b", body, flags=re.IGNORECASE):
            out = f"{body} OFFSET 0 ROWS FETCH NEXT {lim} ROWS ONLY"
        else:
            out = f"{body} ORDER BY (SELECT NULL) OFFSET 0 ROWS FETCH NEXT {lim} ROWS ONLY"
    return out


_ISO_TZ_RE = __import__("re").compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})$")


def _normalize_mssql_params(params: tuple[Any, ...] | list[Any]) -> tuple[Any, ...]:
    from datetime import datetime, timezone

    out: list[Any] = []
    for p in params:
        if isinstance(p, str) and _ISO_TZ_RE.match(p):
            dt = datetime.fromisoformat(p.replace("Z", "+00:00"))
            out.append(dt.astimezone(timezone.utc).replace(tzinfo=None) if dt.tzinfo else dt)
        else:
            out.append(p)
    return tuple(out)


class MssqlCompatConnection:
    """Lightweight sqlite3.Connection-compatible wrapper backed by a SQLAlchemy Engine connection."""

    def __init__(self, engine: Engine) -> None:
        self._sa_conn = engine.connect()
        self._raw = self._sa_conn.connection.driver_connection
        self.isolation_level: str | None = None

    @property
    def in_transaction(self) -> bool:
        return True

    def execute(self, sql: str, params: tuple[Any, ...] | list[Any] = ()) -> _CompatCursor:
        adapted = _adapt_sqlite_sql_to_mssql(sql)
        norm_params = _normalize_mssql_params(params) if params else ()
        cur = self._raw.cursor()
        is_insert = adapted.lstrip().upper().startswith("INSERT ")
        last_id: int | None = None
        if is_insert and "OUTPUT " not in adapted.upper():
            batch = f"SET NOCOUNT ON; {adapted.rstrip(';')}; SELECT CAST(SCOPE_IDENTITY() AS BIGINT);"
            cur.execute(batch, norm_params)
            r = cur.fetchone()
            if r and r[0] is not None:
                last_id = int(r[0])
            return _CompatCursor(cur, lastrowid=last_id)
        cur.execute(adapted, norm_params)
        return _CompatCursor(cur, lastrowid=last_id)

    def commit(self) -> None:
        self._raw.commit()

    def rollback(self) -> None:
        self._raw.rollback()

    def close(self) -> None:
        try:
            self._sa_conn.close()
        except Exception:
            pass

