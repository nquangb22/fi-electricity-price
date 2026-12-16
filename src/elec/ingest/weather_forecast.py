"""Open-Meteo archived weather *forecasts* (no key) → weather_forecast.

Tomorrow's price depends on tomorrow's wind and cold, so the model needs what was *forecast*, not
what was measured. The Previous Runs API keeps old forecasts by lead time: `_previous_day2` is the
value predicted 48 h before the valid time. Storing the lead lets the model pick only forecasts
that already existed when a price forecast is issued (see forecast/model.py).

- Model: ECMWF IFS 0.25°. Wind at 100 m (turbine height) near the big wind farm areas,
  temperature where people live.
- For valid times further ahead than the lead, the API returns its newest run; those rows are
  overwritten with the final value on later runs (daily window starts 3 days back).
- Licence: CC BY 4.0, "Weather data by Open-Meteo.com"; free tier is non-commercial.

Usage
    python -m elec.ingest.weather_forecast                       # last 3 days + 3 days ahead
    python -m elec.ingest.weather_forecast --start 2025-01-01    # backfill
"""

from __future__ import annotations

import argparse
import sys
import time

import pandas as pd

URL = "https://previous-runs-api.open-meteo.com/v1/forecast"
WEATHER_MODEL = "ecmwf_ifs025"
HISTORY_START = "2025-01-01"
LEADS = (2, 3)              # days; which one is allowed depends on the issue time
DAYS_AHEAD = 3
MAX_DAYS = 90               # per request
VARIABLES = {"wind_ms": "wind_speed_100m", "temp_c": "temperature_2m"}
POINTS = {                  # name: (lat, lon, metrics we keep)
    "pori": (61.50, 21.80, ("wind_ms",)),
    "vaasa": (63.10, 21.80, ("wind_ms", "temp_c")),
    "kalajoki": (64.26, 23.95, ("wind_ms",)),
    "kemi": (65.67, 24.52, ("wind_ms",)),
    "kajaani": (64.60, 27.70, ("wind_ms", "temp_c")),
    "helsinki": (60.32, 24.96, ("temp_c",)),
    "tampere": (61.50, 23.76, ("temp_c",)),
}
COLUMNS = ["ts_utc", "point", "metric", "lead_days", "value"]


def parse(payload: list[dict]) -> pd.DataFrame:
    """One JSON object per point (same order as POINTS) → long rows; missing values dropped."""
    if not isinstance(payload, list) or len(payload) != len(POINTS):
        raise ValueError(f"Open-Meteo: expected {len(POINTS)} locations")
    frames = []
    for (point, (_, _, metrics)), loc in zip(POINTS.items(), payload, strict=True):
        hourly = loc["hourly"]
        ts = pd.to_datetime(hourly["time"], utc=True)
        for metric in metrics:
            unit = loc["hourly_units"][f"{VARIABLES[metric]}_previous_day{LEADS[0]}"]
            if unit != {"wind_ms": "m/s", "temp_c": "°C"}[metric]:
                raise ValueError(f"Open-Meteo: unexpected unit {unit!r} for {metric}")
            for lead in LEADS:
                frames.append(pd.DataFrame({
                    "ts_utc": ts, "point": point, "metric": metric, "lead_days": lead,
                    "value": pd.to_numeric(hourly[f"{VARIABLES[metric]}_previous_day{lead}"])}))
    return pd.concat(frames, ignore_index=True).dropna(subset=["value"])[COLUMNS]


def fetch(start: str, end: str) -> pd.DataFrame:
    """Valid dates start…end (both inclusive, UTC)."""
    from elec.ingest.http import get

    hourly = [f"{v}_previous_day{n}" for v in VARIABLES.values() for n in LEADS]
    last = pd.Timestamp(end)
    frames = []
    for chunk in pd.date_range(start, last, freq=f"{MAX_DAYS}D"):
        if frames:
            time.sleep(1)
        chunk_end = min(chunk + pd.Timedelta(days=MAX_DAYS - 1), last)
        frames.append(parse(get(URL, timeout=120, params={
            "latitude": ",".join(str(p[0]) for p in POINTS.values()),
            "longitude": ",".join(str(p[1]) for p in POINTS.values()),
            "hourly": ",".join(hourly), "models": WEATHER_MODEL, "timezone": "GMT",
            "wind_speed_unit": "ms",
            "start_date": f"{chunk:%Y-%m-%d}", "end_date": f"{chunk_end:%Y-%m-%d}",
        }).json()))
    return pd.concat(frames, ignore_index=True)


def upsert(df: pd.DataFrame, batch: int = 20_000) -> int:
    """Arrays + unnest: the backfill is ~300k rows, far too slow one by one over the network."""
    from sqlalchemy import text

    from elec.db.conn import get_engine

    sql = text("""
        INSERT INTO weather_forecast (ts_utc, point, metric, lead_days, value)
        SELECT * FROM unnest(CAST(:ts_utc AS timestamptz[]), CAST(:point AS text[]),
                             CAST(:metric AS text[]), CAST(:lead_days AS smallint[]),
                             CAST(:value AS real[]))
        ON CONFLICT (ts_utc, point, metric, lead_days)
        DO UPDATE SET value = EXCLUDED.value, fetched_at = now()
    """)
    with get_engine().begin() as conn:
        for i in range(0, len(df), batch):
            part = df.iloc[i:i + batch]
            conn.execute(sql, {"ts_utc": [t.to_pydatetime() for t in part["ts_utc"]],
                               **{c: part[c].tolist() for c in COLUMNS[1:]}})
    return len(df)


def _first_stored() -> pd.Timestamp | None:
    from sqlalchemy import text

    from elec.db.conn import get_engine

    with get_engine().connect() as conn:
        return conn.execute(text("SELECT min(ts_utc) FROM weather_forecast")).scalar()


def run(start: str | None = None, end: str | None = None, dry_run: bool = False) -> int:
    today = pd.Timestamp.now(tz="UTC").normalize()
    if start is None:
        start = str((today - pd.Timedelta(days=3)).date())
        if not dry_run and _first_stored() is None:
            start = HISTORY_START        # new table: the model needs history to learn from
            print(f"weather_forecast is empty, backfilling from {start}")
    end = end or str((today + pd.Timedelta(days=DAYS_AHEAD)).date())
    df = fetch(start, end)
    print(f"weather_forecast: {len(df)} rows  {df['ts_utc'].min()} → {df['ts_utc'].max()}")
    return 0 if dry_run else upsert(df)


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ingest archived weather forecasts (Open-Meteo)")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    run(a.start, a.end, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
