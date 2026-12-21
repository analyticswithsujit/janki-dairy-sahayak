"""Prep suggestion: forecast short-notice demand + already-booked orders + safety stock.

prep(d, item) = round_up( forecast(d, item) + booked(d, item) + z * sigma(item) )
sigma is the residual std of the model on the last 8 weeks of rolling backtests, so the buffer
grows for items the model finds hard (paneer at weddings) and shrinks for easy ones (bread).
"""
from __future__ import annotations

import math
from datetime import date, timedelta

import numpy as np
import pandas as pd
import psycopg

from app.forecast.backtest import backtest, load_frame
from app.forecast.data import load_booked
from app.forecast.models import HORIZON, LightGBMForecaster

STEP = {"ghee": 0.5, "paneer": 0.5, "butter": 0.5, "makhan": 0.5, "bread": 1.0}


def prep_plan(conn: psycopg.Connection, today: date, z: float | None = None) -> list[dict]:
    if z is None:
        z = _setting(conn, "safety_stock_z")
    hist = load_frame(conn, date(2025, 1, 1), today - timedelta(days=1))
    cal_end = today + timedelta(days=HORIZON - 1)
    fut = load_frame(conn, today, cal_end).drop(columns=["y"])
    bt = backtest(hist, [LightGBMForecaster()], n_origins=4, step_days=14)
    sigma = bt.assign(r=bt["y"] - bt["yhat"]).groupby("item")["r"].std().to_dict()
    model = LightGBMForecaster().fit(hist)
    fut = fut.assign(forecast=model.predict(fut))
    booked = load_booked(conn, today, cal_end)
    if booked.empty:
        booked = pd.DataFrame(columns=["date", "item", "booked"])
    fut = fut.merge(booked, on=["date", "item"], how="left").fillna({"booked": 0.0})
    out = []
    for r in fut.sort_values(["date", "item"]).itertuples():
        step = STEP[r.item]
        safety = z * float(sigma.get(r.item, 0.0) or 0.0)
        raw = r.forecast + r.booked + safety
        out.append({"date": r.date.date().isoformat(), "item": r.item, "forecast": round(float(r.forecast), 2),
                    "booked": round(float(r.booked), 2), "safety": round(safety, 2),
                    "prep": math.ceil(raw / step) * step, "event": r.top_event if isinstance(r.top_event, str) else None,
                    "lift": round(float(r.event_lift * r.season_lift), 2)})
    return out


def _setting(conn: psycopg.Connection, key: str) -> float:
    row = conn.execute("select value from settings where key=%s", (key,)).fetchone()
    return float(row["value"] if isinstance(row, dict) else row[0])


def learn_lifts(conn: psycopg.Connection, today: date, min_obs: int = 2) -> int:
    """After events pass, learn the shop's real lift = actual / baseline (same weekday, 4 prior weeks,
    excluding other event days) and upsert into learned_lift, which then overrides the priors."""
    hist = load_frame(conn, date(2025, 1, 1), today - timedelta(days=1))
    ev = pd.DataFrame(conn.execute(
        "select e.date, e.event_key from events e join event_impact i using (event_key) "
        "where e.date < %s and i.event_type <> 'season'", (today,)).fetchall())
    if ev.empty:
        return 0
    ev.columns = ["date", "event_key"]
    ev["date"] = pd.to_datetime(ev["date"])
    h = hist.set_index(["item", "date"])["y"]
    quiet = hist[(hist["event_lift"] <= 1.05)].set_index(["item", "date"])["y"]
    ratios: dict[tuple[str, str], list[float]] = {}
    for item in hist["item"].unique():
        for d, key in ev[["date", "event_key"]].itertuples(index=False):
            prev = [d - pd.Timedelta(weeks=k) for k in range(1, 5)]
            base = [quiet.get((item, p)) for p in prev]
            base = [b for b in base if b is not None and not np.isnan(b)]
            actual = h.get((item, d))
            if len(base) >= 2 and actual is not None and np.mean(base) > 0:
                ratios.setdefault((key, item), []).append(actual / np.mean(base))
    n = 0
    for (key, item), rs in ratios.items():
        if len(rs) >= min_obs:
            conn.execute("insert into learned_lift (event_key, item, lift, n_obs, updated_at) values (%s,%s,%s,%s,now()) "
                         "on conflict (event_key, item) do update set lift = excluded.lift, n_obs = excluded.n_obs, "
                         "updated_at = now()", (key, item, round(float(np.median(rs)), 2), len(rs)))
            n += 1
    return n
