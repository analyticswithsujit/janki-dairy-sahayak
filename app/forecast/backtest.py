"""Rolling-origin backtest: refit at each origin, forecast the next 14 days, score WAPE / MAPE / bias.

Usage: python -m app.forecast.backtest [--origins 12] [--prophet]
"""
from __future__ import annotations

import argparse
from datetime import date

import numpy as np
import pandas as pd
import psycopg

from app.forecast.data import load_calendar, load_target
from app.forecast.models import HORIZON, CalendarNaive, LightGBMForecaster, ProphetForecaster, SeasonalNaive


def wape(y: np.ndarray, yhat: np.ndarray) -> float:
    return float(np.abs(y - yhat).sum() / max(np.abs(y).sum(), 1e-9))


def mape(y: np.ndarray, yhat: np.ndarray) -> float:
    m = y > 0
    return float(np.mean(np.abs(y[m] - yhat[m]) / y[m])) if m.any() else float("nan")


def load_frame(conn: psycopg.Connection, start: date, end: date, use_learned_lift: bool = True) -> pd.DataFrame:
    cal = load_calendar(conn, start, end, use_learned_lift=use_learned_lift)
    return load_target(conn, start, end).merge(cal, on=["date", "item"], how="left")


def backtest(df: pd.DataFrame, models: list, n_origins: int = 12, step_days: int = 28) -> pd.DataFrame:
    last = df["date"].max()
    origins = [last - pd.Timedelta(days=HORIZON + i * step_days) for i in range(n_origins)][::-1]
    rows = []
    for origin in origins:
        hist = df[df["date"] <= origin]
        fut = df[(df["date"] > origin) & (df["date"] <= origin + pd.Timedelta(days=HORIZON))]
        for m in models:
            pred = m.fit(hist).predict(fut.drop(columns=["y"]))
            rows.append(fut.assign(model=m.name, origin=origin, yhat=pred))
    return pd.concat(rows, ignore_index=True)


def score(bt: pd.DataFrame) -> pd.DataFrame:
    out = []
    for (model, item), g in bt.groupby(["model", "item"]):
        y, yh = g["y"].to_numpy(), g["yhat"].to_numpy()
        out.append({"model": model, "item": item, "wape": wape(y, yh), "mape": mape(y, yh),
                    "bias": float((yh - y).sum() / max(y.sum(), 1e-9))})
    for model, g in bt.groupby("model"):
        y, yh = g["y"].to_numpy(), g["yhat"].to_numpy()
        out.append({"model": model, "item": "ALL", "wape": wape(y, yh), "mape": mape(y, yh),
                    "bias": float((yh - y).sum() / max(y.sum(), 1e-9))})
    return pd.DataFrame(out)


def event_window_score(bt: pd.DataFrame, min_lift: float = 1.3) -> pd.DataFrame:
    """Same metrics, only on festival / wedding days: where a shop actually runs out."""
    return score(bt[bt["event_lift"] * bt["season_lift"] >= min_lift])


def main() -> None:
    from app.config import get_settings
    p = argparse.ArgumentParser()
    p.add_argument("--origins", type=int, default=12)
    p.add_argument("--prophet", action="store_true")
    a = p.parse_args()
    with psycopg.connect(get_settings().database_owner_url) as conn:
        end = conn.execute("select max(sale_date) from walk_in_sales").fetchone()[0]
        df = load_frame(conn, date(2025, 1, 1), end, use_learned_lift=False)   # no peeking at learned lifts
    models = [SeasonalNaive(), CalendarNaive(), LightGBMForecaster()] + ([ProphetForecaster()] if a.prophet else [])
    bt = backtest(df, models, a.origins)
    pd.set_option("display.width", 140)
    allm = score(bt)
    ev = event_window_score(bt)
    print(f"Rolling-origin backtest: {a.origins} origins x {HORIZON}-day horizon, data to {end}\n")
    print("All days:\n", allm.pivot(index="item", columns="model", values="wape").round(3).to_string(), "\n")
    print("Festival / wedding days (lift >= 1.3):\n",
          ev.pivot(index="item", columns="model", values="wape").round(3).to_string())
    md = ["| model | WAPE all days | MAPE all days | bias | WAPE on festival/wedding days |", "|---|---|---|---|---|"]
    for _, r in allm[allm["item"] == "ALL"].iterrows():
        e = ev[(ev["model"] == r["model"]) & (ev["item"] == "ALL")]["wape"].iloc[0]
        md.append(f"| {r['model']} | {r['wape']:.1%} | {r['mape']:.1%} | {r['bias']:+.1%} | {e:.1%} |")
    print("\n" + "\n".join(md))


if __name__ == "__main__":
    main()
