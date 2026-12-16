"""Next-day price forecast: gradient boosting vs. seasonal-naive, with an honest walk-forward test.

Availability rules (FR-18, FR-21) — what is known when the forecast for Helsinki day T is issued:
- Issue time (backtest): (T-1) 09:00 UTC, i.e. before the day-ahead results for T come out
  (~12:45 CET). The daily 12:30 UTC run is usually a day earlier than that, right after the prices
  for T-1 came out: `backtest --issue-hours-before 35.5` measures that case. Live runs train with
  the same issue offset as they predict with.
- Prices: complete up to and including day T-1 (published on T-2 afternoon). Nothing from T.
- Weather / grid observations: strictly before the issue time.
- Weather forecasts: only a lead time whose forecasts all existed at issue time (`weather_lead`).

Usage
    python -m elec.forecast.model backtest --days 70    # walk-forward, writes to price_forecast
    python -m elec.forecast.model predict               # next day without published prices
"""

from __future__ import annotations

import argparse
import sys

import numpy as np
import pandas as pd
from sklearn.ensemble import HistGradientBoostingRegressor

from elec.analysis.cheapest import cheapest_window
from elec.db.queries import FORECAST_MODEL
from elec.forecast.baseline import seasonal_naive

TZ = "Europe/Helsinki"
MODEL = FORECAST_MODEL
ISSUE_OFFSET = pd.Timedelta(hours=15)       # before 00:00 UTC of the target day = T-1 09:00 UTC
# An ECMWF run is online roughly 7–8 h after its start time
WEATHER_DELAY = pd.Timedelta(hours=8)
WEATHER_LEADS = (2, 3)                      # days, as stored by ingest/weather_forecast.py
QUANTILES = {"p10": 0.1, "p90": 0.9}
CALIBRATION_DAYS = 56                       # held back to measure how far the P10–P90 band misses
MIN_FIT_DAYS = 90                           # no calibration if less history than this would remain
# Fingrid *actuals* (load, wind) as of the issue time made the 70-day backtest worse
# (MAE 45.3 vs 43.0 without them, 2026-12-15): they say little about tomorrow. Kept in the DB;
# the useful signal should be Fingrid's day-ahead *forecasts* — see docs/notes.md.
USE_GRID_ACTUALS = False
# Fixed-date Finnish public holidays (moving ones — Easter, Midsummer, Ascension — not yet)
FIXED_HOLIDAYS = {(1, 1), (1, 6), (5, 1), (12, 6), (12, 24), (12, 25), (12, 26)}


# ---------- feature building (pure, tested for leakage) ----------

def _local_day_slot(index: pd.DatetimeIndex) -> tuple[pd.DatetimeIndex, np.ndarray]:
    local = index.tz_convert(TZ)
    day = local.tz_localize(None).normalize()
    slot = (local.hour * 4 + local.minute // 15).to_numpy()
    return day, slot


def target_index(day) -> pd.DatetimeIndex:
    """All 15-min slot starts (UTC) of a Helsinki day — 92/96/100 slots."""
    d = pd.Timestamp(day).normalize()
    start = d.tz_localize(TZ).tz_convert("UTC")
    end = (d + pd.Timedelta(days=1)).tz_localize(TZ).tz_convert("UTC")
    return pd.date_range(start, end, freq="15min", inclusive="left")


def issue_time(day, offset: pd.Timedelta = ISSUE_OFFSET) -> pd.Timestamp:
    return pd.Timestamp(day).normalize().tz_localize("UTC") - offset


def weather_lead(offset: pd.Timedelta) -> int:
    """Shortest stored lead (days) at which the forecasts for the *whole* target day already
    existed at issue time. The day ends at 22:00 UTC at the latest (Helsinki winter time)."""
    day_end = pd.Timedelta(hours=22)
    for lead in WEATHER_LEADS:
        if day_end - pd.Timedelta(days=lead) <= -offset - WEATHER_DELAY:
            return lead
    raise ValueError(f"no stored weather forecast is old enough for issue offset {offset}")


def _asof_window_means(obs: pd.DataFrame, at: pd.DatetimeIndex, prefix: str) -> pd.DataFrame:
    """For each time in `at`, mean of each column over the 24 h and 6 h strictly before it."""
    out = pd.DataFrame(index=at)
    if obs is None or obs.empty:
        return out
    obs = obs.sort_index()
    cum = obs.fillna(0).cumsum()
    cnt = obs.notna().cumsum()
    for hours in (24, 6):
        hi = at - pd.Timedelta(seconds=1)              # strictly before issue time
        lo = at - pd.Timedelta(hours=hours) - pd.Timedelta(seconds=1)
        s_hi = cum.reindex(hi, method="ffill").to_numpy()
        s_lo = cum.reindex(lo, method="ffill").fillna(0).to_numpy()
        n_hi = cnt.reindex(hi, method="ffill").to_numpy()
        n_lo = cnt.reindex(lo, method="ffill").fillna(0).to_numpy()
        with np.errstate(invalid="ignore", divide="ignore"):
            mean = (s_hi - s_lo) / (n_hi - n_lo)
        for i, col in enumerate(obs.columns):
            out[f"{prefix}{col}_{hours}h"] = mean[:, i]
    return out


def forecast_features(targets: pd.DatetimeIndex, weather_fc: pd.DataFrame,
                      lead: int) -> pd.DataFrame:
    """Forecast wind power, wind speed and temperature for each slot, their average over the
    target day, and the change of that average from the day before — yesterday's price is the
    strongest feature, so what matters is how the weather differs from yesterday."""
    fc = weather_fc[lead]
    wind = fc["wind_ms"]
    hourly = pd.DataFrame({
        # rough turbine power curve: grows with the cube of wind speed, full power from 12 m/s
        "power": ((wind / 12) ** 3).clip(upper=1).mean(axis=1),
        "wind": wind.mean(axis=1),
        "temp": fc["temp_c"].mean(axis=1)})
    slots = hourly.resample("15min").interpolate(limit=3)
    day, _ = _local_day_slot(slots.index)
    daily = slots.groupby(day).mean()
    t_day, _ = _local_day_slot(targets)
    at_slot = slots.reindex(targets)
    out = pd.DataFrame(index=targets)
    for c in hourly.columns:
        today = daily[c].reindex(t_day).to_numpy()
        out[f"fc_{c}"] = at_slot[c].to_numpy()
        out[f"fc_{c}_day"] = today
        out[f"fc_{c}_change"] = today - daily[c].reindex(t_day - pd.Timedelta(days=1)).to_numpy()
    return out


def build_features(prices: pd.Series, targets: pd.DatetimeIndex,
                   weather: pd.DataFrame | None = None,
                   grid: pd.DataFrame | None = None,
                   weather_fc: pd.DataFrame | None = None,
                   offset: pd.Timedelta = ISSUE_OFFSET) -> pd.DataFrame:
    """Feature matrix for `targets` (UTC slot starts) using only data available at issue time.

    `prices` may contain the targets' own prices — they are never read for the target day.
    `offset`: issue time as time before 00:00 UTC of the target day; default T-1 09:00 UTC.
    """
    p_day, p_slot = _local_day_slot(prices.index)
    long = pd.Series(prices.to_numpy(), index=pd.MultiIndex.from_arrays([p_day, p_slot]))
    long = long[~long.index.duplicated()]              # DST fall-back: keep first 03:xx
    by_day = pd.DataFrame({"price": prices.to_numpy(), "day": p_day, "slot": p_slot})
    stats = by_day.groupby("day")["price"].agg(["mean", "min", "max", "std"])
    evening = by_day[by_day["slot"] >= 72].groupby("day")["price"].mean()   # 18:00–24:00
    week_mean = stats["mean"].rolling(7, min_periods=4).mean()

    t_day, t_slot = _local_day_slot(targets)
    f = pd.DataFrame(index=targets)
    f["slot"] = t_slot
    f["hour"] = t_slot // 4
    local = targets.tz_convert(TZ)
    f["dow"] = local.day_of_week
    f["month"] = local.month
    f["is_weekend"] = (local.day_of_week >= 5).astype(int)
    f["is_holiday"] = [int((m, d) in FIXED_HOLIDAYS) for m, d in zip(local.month, local.day)]

    for lag in (1, 2, 7):
        key = pd.MultiIndex.from_arrays([t_day - pd.Timedelta(days=lag), t_slot])
        f[f"lag{lag}d"] = long.reindex(key).to_numpy()
    prev = t_day - pd.Timedelta(days=1)
    for c in stats.columns:
        f[f"d1_{c}"] = stats[c].reindex(prev).to_numpy()
    f["d1_evening"] = evening.reindex(prev).to_numpy()
    f["d7_mean"] = week_mean.reindex(prev).to_numpy()
    f["lag1d_rel"] = f["lag1d"] - f["d1_mean"]          # shape of yesterday's curve

    issue = pd.DatetimeIndex(t_day).tz_localize("UTC") - offset
    for obs, prefix in ((weather, "w_"), (grid, "g_")):
        if obs is not None and not obs.empty:
            uniq = pd.DatetimeIndex(issue.unique())
            means = _asof_window_means(obs, uniq, prefix)
            f = f.join(means.reindex(issue).set_index(targets))
    if weather_fc is not None and not weather_fc.empty:
        f = f.join(forecast_features(targets, weather_fc, weather_lead(offset)))
    return f


# ---------- model ----------

def _band_scale(point: pd.Series) -> pd.Series:
    """Misses grow with the price level; +20 keeps the band open when prices are near zero."""
    return point.abs() + 20


def band_margins(pred: pd.DataFrame, actual: pd.Series) -> dict:
    """Conformal calibration: how far P10 and P90 must move (relative to the price level) so that
    each side would have missed only 10 % of these held-out prices. Negative = band too wide."""
    scale = _band_scale(pred["point"])
    return {"p10": float(np.quantile((pred["p10"] - actual) / scale, 0.9)),
            "p90": float(np.quantile((actual - pred["p90"]) / scale, 0.9))}


def fit_calibrated(X: pd.DataFrame, y: pd.Series) -> dict:
    """`fit` on everything, plus band margins measured by a second fit that has not seen the last
    CALIBRATION_DAYS. Quantile models alone are overconfident: they only know past price levels."""
    models = fit(X, y)
    day, _ = _local_day_slot(X.index)
    held = day >= day.max() - pd.Timedelta(days=CALIBRATION_DAYS - 1)
    if day[~held].nunique() >= MIN_FIT_DAYS:
        models["margins"] = band_margins(predict(fit(X[~held], y[~held]), X[held]), y[held])
    return models


def fit(X: pd.DataFrame, y: pd.Series) -> dict:
    """Median-ish point model (MAE loss) + P10/P90 quantile models."""
    common = {"max_iter": 400, "learning_rate": 0.05, "max_leaf_nodes": 31,
                  "min_samples_leaf": 40, "l2_regularization": 1.0, "random_state": 0}
    models = {"point": HistGradientBoostingRegressor(loss="absolute_error", **common)}
    for name, q in QUANTILES.items():
        models[name] = HistGradientBoostingRegressor(loss="quantile", quantile=q, **common)
    for m in models.values():
        m.fit(X, y)
    models["columns"] = list(X.columns)
    return models


def predict(models: dict, X: pd.DataFrame) -> pd.DataFrame:
    X = X.reindex(columns=models["columns"])
    out = pd.DataFrame({k: models[k].predict(X) for k in ("point", *QUANTILES)}, index=X.index)
    if "margins" in models:
        scale = _band_scale(out["point"])
        out["p10"] -= models["margins"]["p10"] * scale
        out["p90"] += models["margins"]["p90"] * scale
    out["p10"] = np.minimum(out["p10"], out["point"])
    out["p90"] = np.maximum(out["p90"], out["point"])
    return out


def _training_set(prices, weather, grid, weather_fc, before_day,
                  offset: pd.Timedelta = ISSUE_OFFSET) -> tuple[pd.DataFrame, pd.Series]:
    """All slots of days < before_day that have a known price."""
    cutoff = pd.Timestamp(before_day).normalize().tz_localize(TZ).tz_convert("UTC")
    y = prices[prices.index < cutoff]
    X = build_features(y, y.index, weather, grid, weather_fc, offset)
    keep = X["lag7d"].notna()                          # need at least a week of history
    return X[keep], y[keep]


def complete_days(prices: pd.Series, min_slots: int = 92) -> list[pd.Timestamp]:
    day, _ = _local_day_slot(prices.index)
    counts = pd.Series(1, index=day).groupby(level=0).size()
    return list(counts[counts >= min_slots].index)


# ---------- backtest ----------

def backtest(prices: pd.Series, weather=None, grid=None, weather_fc=None, test_days: int = 70,
             retrain_every: int = 7, offset: pd.Timedelta = ISSUE_OFFSET) -> pd.DataFrame:
    """Walk-forward: retrain every `retrain_every` days on everything before the block,
    forecast each day of the block. No shuffling, no peeking (FR-19)."""
    days = complete_days(prices)
    test = days[-test_days:]
    rows = []
    for i in range(0, len(test), retrain_every):
        block = test[i:i + retrain_every]
        X_train, y_train = _training_set(prices, weather, grid, weather_fc, block[0], offset)
        models = fit_calibrated(X_train, y_train)
        for day in block:
            idx = target_index(day)
            visible = prices[prices.index < idx[0]]          # target day's prices hidden
            X = build_features(visible, idx, weather, grid, weather_fc, offset)
            pred = predict(models, X)
            pred["seasonal_naive"] = seasonal_naive(visible, idx).to_numpy()
            pred["naive_1d"] = seasonal_naive(visible, idx, lag="1D").to_numpy()
            pred["actual"] = prices.reindex(idx).to_numpy()
            pred["day"] = day
            pred["issued_at"] = issue_time(day, offset)
            rows.append(pred)
        print(f"  block {block[0]:%Y-%m-%d} … {block[-1]:%Y-%m-%d} "
              f"(trained on {len(y_train):,} slots)")
    return pd.concat(rows)


def metrics(bt: pd.DataFrame, hours: float = 3) -> pd.DataFrame:
    """MAE/RMSE per model + 'window regret': how much more (EUR/MWh) you pay if you pick the
    cheapest 3 h window from the forecast instead of from the (unknown) actual prices."""
    bt = bt.dropna(subset=["actual"])
    res = {}
    for name, col in ((MODEL, "point"), ("seasonal_naive", "seasonal_naive"),
                      ("naive_1d", "naive_1d")):
        d = bt.dropna(subset=[col])
        err = d[col] - d["actual"]
        regrets = []
        for _, g in d.groupby("day"):
            w = cheapest_window(g[col], hours)
            paid = g["actual"][(g.index >= w["start"]) & (g.index < w["end"])].mean()
            regrets.append(paid - cheapest_window(g["actual"], hours)["avg_price"])
        res[name] = {"MAE": err.abs().mean(), "RMSE": float(np.sqrt((err ** 2).mean())),
                     f"{hours:g}h window regret": float(np.mean(regrets)),
                     "days": d["day"].nunique()}
    in_band = bt["actual"].between(bt["p10"], bt["p90"]).mean()
    res[MODEL]["P10–P90 coverage"] = float(in_band)
    return pd.DataFrame(res).T


# ---------- persistence ----------

def to_rows(pred: pd.DataFrame, issued_at) -> pd.DataFrame:
    """Wide prediction frame → long price_forecast rows."""
    cols = {"point": MODEL, "p10": f"{MODEL}_p10", "p90": f"{MODEL}_p90",
            "seasonal_naive": "seasonal_naive", "naive_1d": "naive_1d"}
    out = []
    for col, model in cols.items():
        if col not in pred:
            continue
        s = pred[col].dropna()
        issued = pred.loc[s.index, "issued_at"] if "issued_at" in pred else issued_at
        out.append(pd.DataFrame({"target_ts_utc": s.index, "model": model,
                                 "issued_at": issued, "price_eur_mwh": s.round(3).to_numpy()}))
    return pd.concat(out, ignore_index=True)


def save(rows: pd.DataFrame, batch: int = 5000) -> int:
    from sqlalchemy import text

    from elec.db.conn import get_engine

    sql = text("""
        INSERT INTO price_forecast (target_ts_utc, model, issued_at, price_eur_mwh)
        VALUES (:target_ts_utc, :model, :issued_at, :price_eur_mwh)
        ON CONFLICT (target_ts_utc, model, issued_at)
        DO UPDATE SET price_eur_mwh = EXCLUDED.price_eur_mwh
    """)
    records = rows.to_dict("records")
    with get_engine().begin() as conn:
        for i in range(0, len(records), batch):
            conn.execute(sql, records[i:i + batch])
    return len(records)


def _load_all():
    from elec.db.queries import load_grid, load_prices, load_weather, load_weather_forecast

    start, end = pd.Timestamp("2015-01-01", tz="UTC"), pd.Timestamp.now(tz="UTC") \
        + pd.Timedelta(days=5)
    grid = load_grid(start, end) if USE_GRID_ACTUALS else pd.DataFrame()
    return (load_prices(start, end), load_weather(start, end), grid,
            load_weather_forecast(start, end))


def predict_next(day=None, dry_run: bool = False) -> pd.DataFrame:
    """Forecast the first Helsinki day that has no published prices yet (or `day`)."""
    prices, weather, grid, weather_fc = _load_all()
    days = complete_days(prices)
    target = pd.Timestamp(day).normalize() if day else days[-1] + pd.Timedelta(days=1)
    if target - pd.Timedelta(days=1) not in days:
        raise RuntimeError(f"prices for {target - pd.Timedelta(days=1):%Y-%m-%d} "
                           f"are not complete — can't forecast {target:%Y-%m-%d}")
    now = pd.Timestamp.now(tz="UTC").floor("min")
    idx = target_index(target)
    visible = prices[prices.index < idx[0]]
    offset = target.tz_localize("UTC") - now
    X_train, y_train = _training_set(prices, weather, grid, weather_fc, target, offset)
    X = build_features(visible, idx, weather, grid, weather_fc, offset)
    missing = float(X.filter(like="fc_").isna().mean().mean()) if "fc_power" in X else 1.0
    if missing:       # the model copes with gaps, but say so: accuracy drops without the weather
        print(f"WARNING: {missing:.0%} of the weather forecast for {target:%Y-%m-%d} is missing",
              file=sys.stderr)
    pred = predict(fit_calibrated(X_train, y_train), X)
    pred["seasonal_naive"] = seasonal_naive(visible, idx).to_numpy()
    pred["naive_1d"] = seasonal_naive(visible, idx, lag="1D").to_numpy()
    print(f"forecast {target:%Y-%m-%d}: {len(pred)} slots, mean {pred['point'].mean():.1f} "
          f"€/MWh (P10–P90 {pred['p10'].mean():.0f}–{pred['p90'].mean():.0f}), "
          f"trained on {len(y_train):,} slots")
    if not dry_run:
        print(f"saved {save(to_rows(pred, now))} forecast rows")
    return pred


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Price forecast")
    sub = p.add_subparsers(dest="cmd", required=True)
    b = sub.add_parser("backtest")
    b.add_argument("--days", type=int, default=70)
    b.add_argument("--no-save", action="store_true")
    b.add_argument("--issue-hours-before", type=float, default=ISSUE_OFFSET / pd.Timedelta(hours=1),
                   help="issue time, in hours before 00:00 UTC of the target day (default 15 = "
                        "09:00 UTC the day before; 35.5 = the daily run right after publication)")
    f = sub.add_parser("predict")
    f.add_argument("--day")
    f.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)

    if a.cmd == "predict":
        predict_next(a.day, a.dry_run)
        return 0

    prices, weather, grid, weather_fc = _load_all()
    offset = pd.Timedelta(hours=a.issue_hours_before)
    print(f"backtest: {a.days} days, issued {a.issue_hours_before:g} h before the target day, "
          f"weather forecasts {weather_lead(offset)} days old" if not weather_fc.empty else
          f"backtest: {a.days} days, no weather forecasts")
    bt = backtest(prices, weather, grid, weather_fc, test_days=a.days, offset=offset)
    table = metrics(bt)
    print()
    print(table.to_markdown(floatfmt=".2f") if _has_tabulate() else table.round(2))
    base, model = table.loc["seasonal_naive", "MAE"], table.loc[MODEL, "MAE"]
    print(f"\nMAE improvement vs seasonal-naive: {(1 - model / base):.0%}")
    if not a.no_save:
        print(f"saved {save(to_rows(bt, None))} backtest forecast rows")
    return 0


def _has_tabulate() -> bool:
    import importlib.util

    return importlib.util.find_spec("tabulate") is not None


if __name__ == "__main__":
    sys.exit(main())
