"""Forecasters with one interface: fit(history) then predict(dates) for every item.

All models are *direct* multi-horizon models: nothing uses a lag shorter than the 14-day horizon,
so a forecast made on day T never peeks at days after T.
"""
from __future__ import annotations

from dataclasses import dataclass, field

import numpy as np
import pandas as pd

from app.forecast.data import ITEMS

HORIZON = 14


@dataclass
class SeasonalNaive:
    """Baseline: same weekday in the last observed week."""
    name: str = "seasonal_naive"
    _last: pd.DataFrame | None = None

    def fit(self, hist: pd.DataFrame) -> SeasonalNaive:
        last_day = hist["date"].max()
        self._last = hist[hist["date"] > last_day - pd.Timedelta(days=7)].assign(dow=lambda d: d["date"].dt.day_of_week)
        return self

    def predict(self, future: pd.DataFrame) -> np.ndarray:
        m = future.assign(dow=future["date"].dt.day_of_week).merge(
            self._last[["item", "dow", "y"]], on=["item", "dow"], how="left")
        return m["y"].fillna(0).to_numpy()


@dataclass
class CalendarNaive:
    """Baseline + priors: 4-week same-weekday mean, de-lifted, then re-lifted with the target day's calendar."""
    name: str = "calendar_naive"
    _base: pd.DataFrame | None = None

    def fit(self, hist: pd.DataFrame) -> CalendarNaive:
        last_day = hist["date"].max()
        h = hist[hist["date"] > last_day - pd.Timedelta(days=28)].copy()
        h["dow"] = h["date"].dt.day_of_week
        h["clean"] = h["y"] / (h["event_lift"] * h["season_lift"])
        self._base = h.groupby(["item", "dow"], as_index=False)["clean"].mean()
        return self

    def predict(self, future: pd.DataFrame) -> np.ndarray:
        m = future.assign(dow=future["date"].dt.day_of_week).merge(self._base, on=["item", "dow"], how="left")
        return (m["clean"].fillna(0) * m["event_lift"] * m["season_lift"]).to_numpy()


ITEM_DTYPE = pd.CategoricalDtype(categories=list(ITEMS), ordered=True)


def make_features(df: pd.DataFrame) -> pd.DataFrame:
    """df: date, item, y (NaN in the future), event_lift, season_lift. Sorted by item, date."""
    df = df.sort_values(["item", "date"]).copy()
    g = df.groupby("item")["y"]
    for lag in (14, 21, 28, 35):
        df[f"lag_{lag}"] = g.shift(lag)
    df["roll28_lag14"] = g.transform(lambda s: s.shift(14).rolling(28, min_periods=7).mean())
    df["roll7_lag14"] = g.transform(lambda s: s.shift(14).rolling(7, min_periods=3).mean())
    df["dow"] = df["date"].dt.day_of_week
    df["month"] = df["date"].dt.month
    doy = df["date"].dt.day_of_year
    df["doy_sin"], df["doy_cos"] = np.sin(2 * np.pi * doy / 365.25), np.cos(2 * np.pi * doy / 365.25)
    df["t"] = (df["date"] - pd.Timestamp("2025-01-01")).dt.days
    df["lift"] = df["event_lift"] * df["season_lift"]
    # Fixed category list: "paneer" is the same code in fit() and predict(), whatever items a frame holds.
    unknown = set(df["item"]) - set(ITEMS)
    if unknown:
        raise ValueError(f"unknown items: {sorted(unknown)}")
    df["item_code"] = df["item"].astype(ITEM_DTYPE).cat.codes
    return df


FEATURES = ["lag_14", "lag_21", "lag_28", "lag_35", "roll28_lag14", "roll7_lag14", "dow", "month", "doy_sin",
            "doy_cos", "t", "event_lift", "season_lift", "lift", "item_code"]


@dataclass
class LightGBMForecaster:
    """Global model across items. Predicts y / roll28 (a ratio), which keeps items on one scale."""
    name: str = "lightgbm"
    params: dict = field(default_factory=lambda: {
        "objective": "l2", "learning_rate": 0.05, "num_leaves": 15, "min_data_in_leaf": 20,
        "feature_fraction": 0.9, "bagging_fraction": 0.9, "bagging_freq": 1, "lambda_l2": 1.0,
        "verbose": -1, "seed": 7, "num_threads": 2})
    rounds: int = 400
    _model: object = None
    _hist: pd.DataFrame | None = None

    def fit(self, hist: pd.DataFrame) -> LightGBMForecaster:
        import lightgbm as lgb
        f = make_features(hist).dropna(subset=["roll28_lag14", "lag_35"])
        scale = f["roll28_lag14"].clip(lower=0.1)
        ds = lgb.Dataset(f[FEATURES], label=f["y"] / scale, categorical_feature=["item_code"])
        self._model = lgb.train(self.params, ds, num_boost_round=self.rounds)
        self._hist = hist
        return self

    def predict(self, future: pd.DataFrame) -> np.ndarray:
        both = pd.concat([self._hist, future.assign(y=np.nan)], ignore_index=True)
        f = make_features(both)
        f = f[f["date"].isin(future["date"].unique())]
        f = future[["date", "item"]].merge(f, on=["date", "item"], how="left")
        ratio = self._model.predict(f[FEATURES])
        return np.clip(ratio * f["roll28_lag14"].clip(lower=0.1).to_numpy(), 0, None)


@dataclass
class ProphetForecaster:
    """One Prophet model per item, with the Patna festival calendar as a regressor. Optional extra."""
    name: str = "prophet"
    _models: dict = field(default_factory=dict)

    def fit(self, hist: pd.DataFrame) -> ProphetForecaster:
        from prophet import Prophet
        for item, h in hist.groupby("item"):
            m = Prophet(weekly_seasonality=True, yearly_seasonality=True, daily_seasonality=False)
            m.add_regressor("lift")
            m.fit(h.assign(ds=h["date"], lift=h["event_lift"] * h["season_lift"])[["ds", "y", "lift"]])
            self._models[item] = m
        return self

    def predict(self, future: pd.DataFrame) -> np.ndarray:
        out = np.zeros(len(future))
        for item, m in self._models.items():
            idx = (future["item"] == item).to_numpy()
            f = future[idx]
            fc = m.predict(f.assign(ds=f["date"], lift=f["event_lift"] * f["season_lift"])[["ds", "lift"]])
            out[idx] = np.clip(fc["yhat"].to_numpy(), 0, None)
        return out
