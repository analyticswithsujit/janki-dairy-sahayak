"""Apply db/migrations/*.sql in order, once each. Usage: python -m scripts.migrate [--reset]"""
from __future__ import annotations

import argparse
from pathlib import Path

import psycopg
from psycopg import sql

from app.config import get_settings

MIGRATIONS = Path(__file__).resolve().parent.parent / "db" / "migrations"


def migrate(owner_url: str, app_password: str, reset: bool = False) -> list[str]:
    applied: list[str] = []
    with psycopg.connect(owner_url, autocommit=True) as conn:
        if reset:
            conn.execute("drop schema public cascade; create schema public;")
            conn.execute("grant usage on schema public to public")
        has_table = conn.execute("select to_regclass('public.schema_migrations') is not null").fetchone()[0]
        done = set()
        if has_table:
            done = {r[0] for r in conn.execute("select version from schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.stem in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text())
                conn.execute("insert into schema_migrations (version) values (%s)", (path.stem,))
            applied.append(path.stem)
        conn.execute(sql.SQL("alter role janki_app with login password {}").format(sql.Literal(app_password)))
    return applied


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--reset", action="store_true", help="drop and recreate the public schema first")
    args = p.parse_args()
    s = get_settings()
    applied = migrate(s.database_owner_url, s.janki_app_db_password, args.reset)
    print(f"applied {len(applied)} migration(s): {', '.join(applied) or 'none'}")


if __name__ == "__main__":
    main()
