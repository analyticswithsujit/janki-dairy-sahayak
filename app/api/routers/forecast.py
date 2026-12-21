import time
from datetime import date

import psycopg
from fastapi import APIRouter, Depends

from app.api.deps import db
from app.forecast.prep import prep_plan
from app.security.auth import Principal, Role, require_roles
from app.timeutil import shop_today

router = APIRouter(prefix="/forecast", tags=["forecast"])


_CACHE: dict[date, tuple[float, list[dict]]] = {}
TTL_S = 600


@router.get("/prep")
def prep(p: Principal = Depends(require_roles(Role.SHOPKEEPER)), conn: psycopg.Connection = Depends(db)) -> dict:
    """Next 14 days: forecast + booked + safety stock per item, with the festival driving it.
    The model refit is cached for 10 minutes; booked orders in the plan can be up to that stale."""
    today = shop_today()
    hit = _CACHE.get(today)
    if hit and time.monotonic() - hit[0] < TTL_S:
        plan = hit[1]
    else:
        plan = prep_plan(conn, today)
        _CACHE.clear()
        _CACHE[today] = (time.monotonic(), plan)
    events = conn.execute("select date, days_away, event_name, event_name_hi from upcoming_events limit 10").fetchall()
    return {"plan": plan, "upcoming_events": events}
