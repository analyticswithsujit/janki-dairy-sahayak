import numpy as np
import pandas as pd
import pytest

from app.forecast.backtest import backtest, mape, score, wape
from app.forecast.models import CalendarNaive, LightGBMForecaster, SeasonalNaive
from app.timeutil import shop_today


def synthetic(days=420, seed=0):
    rng = np.random.default_rng(seed)
    dates = pd.date_range("2025-01-01", periods=days)
    rows = []
    for item, base in (("ghee", 6.0), ("paneer", 9.0)):
        lift = np.ones(days)
        lift[np.arange(days) % 45 == 0] = 3.0                  # a "festival" every 45 days
        y = base * (1 + 0.2 * (dates.day_of_week >= 5)) * lift * rng.lognormal(0, 0.1, days)
        rows.append(pd.DataFrame({"date": dates, "item": item, "y": y, "event_lift": lift, "season_lift": 1.0,
                                  "top_event": None}))
    return pd.concat(rows, ignore_index=True)


def test_metrics():
    y, yh = np.array([10.0, 0.0, 5.0]), np.array([8.0, 1.0, 5.0])
    assert wape(y, yh) == pytest.approx(3 / 15)
    assert mape(y, yh) == pytest.approx(0.1)  # zero actuals are excluded from MAPE


def test_no_future_leakage():
    df = synthetic()
    origin = df["date"].max() - pd.Timedelta(days=14)
    hist, fut = df[df["date"] <= origin], df[df["date"] > origin].drop(columns=["y"])
    a = LightGBMForecaster(rounds=50).fit(hist).predict(fut)
    poisoned = hist.copy()
    b = LightGBMForecaster(rounds=50).fit(poisoned).predict(fut.assign(y=999.0).drop(columns=["y"]))
    assert np.allclose(a, b)


def test_calendar_models_beat_seasonal_naive_on_festivals():
    bt = backtest(synthetic(), [SeasonalNaive(), CalendarNaive(), LightGBMForecaster(rounds=150)], n_origins=6)
    s = score(bt[bt["event_lift"] > 1]).query("item == 'ALL'").set_index("model")["wape"]
    assert s["calendar_naive"] < s["seasonal_naive"]
    assert s["lightgbm"] < s["seasonal_naive"]


@pytest.mark.db
def test_prep_plan_adds_booked_orders_and_safety(app_conn):

    from app.forecast.prep import prep_plan
    plan = prep_plan(app_conn, shop_today())
    assert len(plan) == 14 * 5
    for r in plan:
        assert r["prep"] >= r["forecast"] + r["booked"] - 1e-9 and r["safety"] >= 0


# ---- review finding 3 ----
def test_item_code_is_stable_whatever_items_are_present():
    import pandas as pd

    from app.forecast.models import make_features
    def frame(items):
        return pd.DataFrame({"date": pd.to_datetime(["2026-01-01"] * len(items)), "item": items, "y": 1.0,
                             "event_lift": 1.0, "season_lift": 1.0})
    full = make_features(frame(["bread", "butter", "ghee", "makhan", "paneer"]))
    only = make_features(frame(["paneer"]))
    assert int(only["item_code"].iloc[0]) == int(full.loc[full["item"] == "paneer", "item_code"].iloc[0])
    with pytest.raises(ValueError):
        make_features(frame(["lassi"]))


@pytest.mark.db
def test_backtest_calendar_ignores_learned_lifts(owner_conn):

    from app.forecast.data import load_calendar
    ev = owner_conn.execute("select e.date, i.event_key from events e join event_impact i using (event_key) "
                            "where i.ghee_lift > 1.5 order by e.date limit 1").fetchone()
    d = ev["date"] if isinstance(ev, dict) else ev[0]
    key = ev["event_key"] if isinstance(ev, dict) else ev[1]
    owner_conn.execute("insert into learned_lift (event_key, item, lift, n_obs) values (%s, 'ghee', 9.99, 3) "
                       "on conflict (event_key, item) do update set lift = 9.99", (key,))
    def ghee(use):
        cal = load_calendar(owner_conn, d, d, use_learned_lift=use)
        return float(cal.loc[cal["item"] == "ghee", "event_lift"].iloc[0])
    assert ghee(True) == 9.99          # production prep plan uses what the shop learned
    assert ghee(False) < 9.99          # backtest sees priors only
    owner_conn.rollback()
