"""Database access: a small connection pool plus helpers for scoped transactions."""
from __future__ import annotations

from collections.abc import Iterator
from contextlib import contextmanager

import psycopg
from psycopg.rows import dict_row
from psycopg_pool import ConnectionPool

from app.config import get_settings

_pool: ConnectionPool | None = None


def get_pool() -> ConnectionPool:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            get_settings().database_url, min_size=1, max_size=10,
            kwargs={"row_factory": dict_row, "autocommit": False}, open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def transaction() -> Iterator[psycopg.Connection]:
    """One transaction: commit on success, roll back on any exception."""
    with get_pool().connection() as conn:
        with conn.transaction():
            yield conn


def get_setting(conn: psycopg.Connection, key: str):
    row = conn.execute("select value from settings where key = %s", (key,)).fetchone()
    if row is None:
        raise KeyError(f"missing setting {key}")
    return row["value"]


def audit(conn: psycopg.Connection, actor: str, role: str, action: str, detail: dict,
          verdict: str = "ok") -> None:
    conn.execute(
        "insert into audit_log (actor, role, action, detail, verdict) values (%s, %s, %s, %s, %s)",
        (actor, role, action, psycopg.types.json.Jsonb(detail), verdict),
    )
