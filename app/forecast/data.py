"""Load the forecasting target and calendar features from Postgres (the single source of truth)."""
from __future__ import annotations

from datetime import date

import pandas as pd
import psycopg

ITEMS = ("ghee", "paneer", "butter", "makhan", "bread")

# Target = demand the shop cannot see in advance: counter sales + orders placed less than 2 days ahead.
# Orders booked earlier are *known* at forecast time and are added on top in the prep plan.
TARGET_SQL = """
with walk as (
  select w.sale_date as date, p.item, sum(w.qty) as qty
  from walk_in_sales w join products p on p.id = w.product_id group by 1, 2
), short_notice as (
  select o.due_date as date, p.item, sum(oi.qty) as qty
  from orders o join order_items oi on oi.order_id = o.id join products p on p.id = oi.product_id
  where o.status = 'fulfilled' and o.due_date - o.created_at::date < 2 group by 1, 2
)
select d::date as date, it.item, coalesce(w.qty, 0) + coalesce(s.qty, 0) as y
from generate_series(%(start)s::date, %(end)s::date, interval '1 day') d
cross join unnest(%(items)s::text[]) as it(item)
left join walk w on w.date = d::date and w.item = it.item
left join short_notice s on s.date = d::date and s.item = it.item
order by 2, 1
"""

CALENDAR_SQL = """
select d::date as date, it.item,
       coalesce(e.event_lift, 1.0) as event_lift, e.top_event,
       coalesce(s.season_lift, 1.0) as season_lift
from generate_series(%(start)s::date, %(end)s::date, interval '1 day') d
cross join unnest(%(items)s::text[]) as it(item)
left join {lift_view} e on e.date = d::date and e.item = it.item
left join season_lift s on s.date = d::date and s.item = it.item
"""

BOOKED_SQL = """
select o.due_date as date, p.item, sum(oi.qty) as booked
from orders o join order_items oi on oi.order_id = o.id join products p on p.id = oi.product_id
where o.status in ('placed', 'confirmed') and o.due_date between %(start)s and %(end)s
group by 1, 2
"""


def _df(conn: psycopg.Connection, sql: str, **params) -> pd.DataFrame:
    params.setdefault("items", list(ITEMS))
    with conn.cursor() as cur:
        cur.execute(sql, params)
        cols = [c.name for c in cur.description]
        rows = cur.fetchall()
    df = pd.DataFrame([tuple(r.values()) if isinstance(r, dict) else r for r in rows], columns=cols)
    for c in df.columns:
        if c == "date":
            df[c] = pd.to_datetime(df[c])
        elif c not in ("item", "top_event"):
            df[c] = df[c].astype(float)
    return df


def load_target(conn: psycopg.Connection, start: date, end: date) -> pd.DataFrame:
    return _df(conn, TARGET_SQL, start=start, end=end)


def load_calendar(conn: psycopg.Connection, start: date, end: date, use_learned_lift: bool = True) -> pd.DataFrame:
    """use_learned_lift=False reads prior lifts only. Backtests must use it: learned_lift is fitted on
    festivals after the backtest origin, which would leak the future into the past."""
    view = "effective_lift" if use_learned_lift else "prior_lift"   # fixed names, never user input
    return _df(conn, CALENDAR_SQL.replace("{lift_view}", view), start=start, end=end)


def load_booked(conn: psycopg.Connection, start: date, end: date) -> pd.DataFrame:
    return _df(conn, BOOKED_SQL, start=start, end=end)
