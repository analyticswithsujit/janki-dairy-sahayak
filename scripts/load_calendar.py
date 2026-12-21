"""Load the Patna festival/wedding calendar CSVs into Postgres (idempotent upsert).

Usage: python -m scripts.load_calendar [--dir db/seed/calendar]
"""
from __future__ import annotations

import argparse
import csv
from pathlib import Path

import psycopg

from app.config import get_settings

DEFAULT_DIR = Path(__file__).resolve().parent.parent / "db" / "seed" / "calendar"
LIFTS = ("ghee_lift", "paneer_lift", "butter_lift", "makhan_lift", "bread_lift")


def _rows(path: Path) -> list[dict]:
    with path.open(encoding="utf-8") as f:
        return list(csv.DictReader(f))


def _none(v: str):
    return None if v in ("", "-") else v


def load_calendar(conn: psycopg.Connection, data_dir: Path = DEFAULT_DIR) -> dict[str, int]:
    impact = _rows(data_dir / "event_impact.csv")
    with conn.cursor() as cur:
        cur.executemany(
            """insert into event_impact (event_key, event_name, event_name_hi, community, event_type, lead_days,
                 ghee_lift, paneer_lift, butter_lift, makhan_lift, bread_lift, why)
               values (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)
               on conflict (event_key) do update set event_name = excluded.event_name,
                 event_name_hi = excluded.event_name_hi, community = excluded.community,
                 event_type = excluded.event_type, lead_days = excluded.lead_days,
                 ghee_lift = excluded.ghee_lift, paneer_lift = excluded.paneer_lift,
                 butter_lift = excluded.butter_lift, makhan_lift = excluded.makhan_lift,
                 bread_lift = excluded.bread_lift, why = excluded.why""",
            [(r["event_key"], r["event_name"], _none(r["event_name_hi"]), _none(r["community"]),
              r["event_type"], int(r["lead_days"] or 0), *(r[k] for k in LIFTS), _none(r["why"]))
             for r in impact],
        )
        events = _rows(data_dir / "events.csv")
        cur.executemany(
            """insert into events (date, event_key, date_status, source, notes)
               values (%s,%s,%s,%s,%s)
               on conflict (date, event_key) do update set date_status = excluded.date_status,
                 source = excluded.source, notes = excluded.notes
               where events.added_by = 'seed'""",   # never overwrite the shopkeeper's edits
            [(r["date"], r["event_key"], r["date_status"], _none(r["source"]), _none(r["notes"])) for r in events],
        )
        seasons = _rows(data_dir / "seasons.csv")
        cur.executemany(
            """insert into seasons (season_key, start_date, end_date, source, notes) values (%s,%s,%s,%s,%s)
               on conflict (season_key, start_date) do update set end_date = excluded.end_date,
                 source = excluded.source, notes = excluded.notes""",
            [(r["season_key"], r["start_date"], r["end_date"], _none(r["source"]), _none(r["notes"]))
             for r in seasons],
        )
        sources = _rows(data_dir / "sources.csv")
        cur.executemany(
            """insert into calendar_sources (code, source, url) values (%s,%s,%s)
               on conflict (code) do update set source = excluded.source, url = excluded.url""",
            [(r["code"], r["source"], _none(r["url"])) for r in sources],
        )
    return {"event_impact": len(impact), "events": len(events), "seasons": len(seasons), "sources": len(sources)}


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--dir", type=Path, default=DEFAULT_DIR)
    args = p.parse_args()
    with psycopg.connect(get_settings().database_owner_url) as conn:
        print(load_calendar(conn, args.dir))


if __name__ == "__main__":
    main()
