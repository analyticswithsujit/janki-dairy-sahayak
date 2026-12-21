from datetime import date

import psycopg
from fastapi import APIRouter, Depends

from app.api.deps import db
from app.forecast.prep import prep_plan
from app.security.auth import Principal, Role, require_roles

router = APIRouter(prefix="/forecast", tags=["forecast"])


@router.get("/prep")
def prep(p: Principal = Depends(require_roles(Role.SHOPKEEPER)), conn: psycopg.Connection = Depends(db)) -> dict:
    """Next 14 days: forecast + booked + safety stock per item, with the festival driving it."""
    plan = prep_plan(conn, date.today())
    events = conn.execute("select date, days_away, event_name, event_name_hi from upcoming_events limit 10").fetchall()
    return {"plan": plan, "upcoming_events": events}
