"""One command for a fresh database: migrate, load the calendar, seed synthetic data.

Usage: python -m scripts.bootstrap [--reset] [--today YYYY-MM-DD]
"""
import argparse
from datetime import date

import psycopg

from app.config import get_settings
from app.timeutil import shop_today
from scripts.load_calendar import load_calendar
from scripts.migrate import migrate
from scripts.seed_synthetic import fix_demo_names, seed


def bootstrap(reset: bool, today: date) -> None:
    s = get_settings()
    print("migrations:", migrate(s.database_owner_url, s.janki_app_db_password, reset))
    with psycopg.connect(s.database_owner_url) as conn:
        print("calendar:", load_calendar(conn))
        if conn.execute("select count(*) from products").fetchone()[0] == 0:
            print("synthetic:", seed(conn, date(2025, 1, 1), today))
        print("demo names re-paired:", fix_demo_names(conn))


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--reset", action="store_true")
    p.add_argument("--today", type=date.fromisoformat, default=shop_today())
    a = p.parse_args()
    bootstrap(a.reset, a.today)
