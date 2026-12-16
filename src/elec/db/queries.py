"""Read helpers shared by the forecast, dashboard and MCP server.

All functions return UTC-indexed pandas objects; callers convert to Europe/Helsinki for display.
"""

from __future__ import annotations

import pandas as pd
from sqlalchemy import text

from elec.db.conn import get_engine

TZ = "Europe/Helsinki"
FORECAST_MODEL = "hgb_v2"      # the version written by forecast/model.py and shown to users


def helsinki_day_bounds(day) -> tuple[pd.Timestamp, pd.Timestamp]:
    """[start, end) in UTC of a Helsinki calendar day (23/24/25 h on DST days)."""
    d = pd.Timestamp(day).date()
    start = pd.Timestamp(d).tz_localize(TZ)
    end = (pd.Timestamp(d) + pd.Timedelta(days=1)).tz_localize(TZ)
    return start.tz_convert("UTC"), end.tz_convert("UTC")


def load_prices(start, end, engine=None) -> pd.Series:
    q = text("SELECT ts_utc, price_eur_mwh FROM spot_price "
             "WHERE ts_utc >= :s AND ts_utc < :e ORDER BY ts_utc")
    df = pd.read_sql(q, engine or get_engine(), params={"s": start, "e": end},
                     index_col="ts_utc")
    s = df["price_eur_mwh"].astype(float)
    s.index = pd.to_datetime(s.index, utc=True)
    return s


def load_day(day, engine=None) -> pd.Series:
    return load_prices(*helsinki_day_bounds(day), engine=engine)


def load_weather(start, end, engine=None) -> pd.DataFrame:
    """Wide frame: columns '<station>_<metric>', hourly UTC index."""
    q = text("SELECT ts_utc, station || '_' || metric AS col, value FROM weather_obs "
             "WHERE ts_utc >= :s AND ts_utc < :e")
    df = pd.read_sql(q, engine or get_engine(), params={"s": start, "e": end})
    if df.empty:
        return pd.DataFrame()
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
    return df.pivot_table(index="ts_utc", columns="col", values="value").sort_index()


def load_grid(start, end, engine=None) -> pd.DataFrame:
    q = text("SELECT ts_utc, metric, value FROM grid_obs WHERE ts_utc >= :s AND ts_utc < :e")
    df = pd.read_sql(q, engine or get_engine(), params={"s": start, "e": end})
    if df.empty:
        return pd.DataFrame()
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
    return df.pivot_table(index="ts_utc", columns="metric", values="value").sort_index()


def load_weather_forecast(start, end, engine=None) -> pd.DataFrame:
    """Wide frame: hourly UTC valid time, columns MultiIndex (lead_days, metric, point)."""
    q = text("SELECT ts_utc, lead_days, metric, point, value FROM weather_forecast "
             "WHERE ts_utc >= :s AND ts_utc < :e")
    df = pd.read_sql(q, engine or get_engine(), params={"s": start, "e": end})
    if df.empty:
        return pd.DataFrame()
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
    return df.pivot(index="ts_utc", columns=["lead_days", "metric", "point"],
                    values="value").sort_index()


def load_forecasts(start, end, model: str | None = None, latest_only: bool = True,
                   engine=None) -> pd.DataFrame:
    """Forecast rows [target_ts_utc, model, issued_at, price_eur_mwh].

    latest_only: keep the most recent issue per (target, model) — what a user would have seen.
    """
    q = ("SELECT target_ts_utc, model, issued_at, price_eur_mwh FROM price_forecast "
         "WHERE target_ts_utc >= :s AND target_ts_utc < :e")
    params = {"s": start, "e": end}
    if model:
        q += " AND model = :m"
        params["m"] = model
    df = pd.read_sql(text(q), engine or get_engine(), params=params)
    if df.empty:
        return df
    for c in ("target_ts_utc", "issued_at"):
        df[c] = pd.to_datetime(df[c], utc=True)
    df["price_eur_mwh"] = df["price_eur_mwh"].astype(float)
    if latest_only:
        df = (df.sort_values("issued_at")
                .drop_duplicates(["target_ts_utc", "model"], keep="last"))
    return df.sort_values(["model", "target_ts_utc"]).reset_index(drop=True)


def last_updated(engine=None) -> dict:
    q = text("SELECT max(fetched_at) AS fetched, max(ts_utc) AS last_slot FROM spot_price")
    with (engine or get_engine()).connect() as c:
        row = c.execute(q).mappings().one()
    return {k: (pd.Timestamp(v) if v is not None else None) for k, v in row.items()}
