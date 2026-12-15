"""Fingrid open data: consumption + wind production → grid_obs.

Needs FINGRID_API_KEY (free, register on data.fingrid.fi). Without a key this step is skipped
and the forecast model simply runs without grid features.

API: GET https://data.fingrid.fi/api/datasets/{id}/data  (header `x-api-key`), paginated JSON.
Dataset IDs — **verify on data.fingrid.fi before relying on them** (spec open question 3):
  124  Electricity consumption in Finland (actual)
  75   Wind power generation, 15 min (actual)

Usage
    python -m elec.ingest.grid                      # last 3 days
    python -m elec.ingest.grid --start 2025-01-01   # backfill
"""

from __future__ import annotations

import argparse
import os
import sys
import time

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

API_URL = "https://data.fingrid.fi/api/datasets/{id}/data"
DATASETS = {"consumption_mw": 124, "wind_mw": 75}
COLUMNS = ["ts_utc", "metric", "value"]
PAGE_SIZE = 20000


def parse_fingrid(payload: dict, metric: str) -> pd.DataFrame:
    """Fingrid JSON {"data": [{startTime, value, ...}]} → [ts_utc, metric, value] at 15 min."""
    rows = payload.get("data") if isinstance(payload, dict) else None
    if rows is None:
        raise ValueError("Fingrid payload has no 'data' list — API format changed?")
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.DataFrame(rows)
    missing = {"startTime", "value"} - set(df.columns)
    if missing:
        raise ValueError(f"Fingrid entries missing fields: {sorted(missing)}")
    s = (pd.Series(df["value"].astype(float).to_numpy(),
                   index=pd.to_datetime(df["startTime"], utc=True))
         .sort_index())
    s = s[~s.index.duplicated()].resample("15min").mean().dropna()   # 3-min/hourly → 15-min
    return pd.DataFrame({"ts_utc": s.index, "metric": metric, "value": s.to_numpy()})


def fetch_dataset(dataset_id: int, start: str, end: str, metric: str = "value",
                  api_key: str | None = None) -> pd.DataFrame:
    from elec.ingest.http import get

    api_key = api_key or os.environ.get("FINGRID_API_KEY")
    if not api_key:
        raise RuntimeError("FINGRID_API_KEY missing — add it to .env")
    rows, page, last_page = [], 1, None
    while True:
        params = {"startTime": pd.Timestamp(start, tz="UTC").isoformat(),
                  "endTime": pd.Timestamp(end, tz="UTC").isoformat(),
                  "format": "json", "pageSize": PAGE_SIZE, "page": page, "sortOrder": "asc"}
        payload = get(API_URL.format(id=dataset_id), params=params,
                      headers={"x-api-key": api_key}).json()
        batch = payload.get("data", [])
        rows.extend(batch)
        # only page 1 carries nextPage/lastPage, so stop on a short page (or lastPage)
        last_page = last_page or (payload.get("pagination") or {}).get("lastPage")
        if len(batch) < PAGE_SIZE or (last_page and page >= last_page):
            break
        page += 1
        time.sleep(2)            # free tier is rate limited (~10 req/min)
    return parse_fingrid({"data": rows}, metric)


def upsert(df: pd.DataFrame, batch: int = 5000) -> int:
    from sqlalchemy import text

    from elec.db.conn import get_engine

    sql = text("""
        INSERT INTO grid_obs (ts_utc, metric, value) VALUES (:ts_utc, :metric, :value)
        ON CONFLICT (ts_utc, metric) DO UPDATE SET value = EXCLUDED.value, fetched_at = now()
    """)
    records = df[COLUMNS].to_dict("records")
    with get_engine().begin() as conn:
        for i in range(0, len(records), batch):
            conn.execute(sql, records[i:i + batch])
    return len(records)


def run(start: str | None = None, end: str | None = None, dry_run: bool = False) -> int:
    if not os.environ.get("FINGRID_API_KEY"):
        print("grid: FINGRID_API_KEY not set — skipping (forecast runs without grid features)")
        return 0
    today = pd.Timestamp.now(tz="UTC").normalize()
    start = start or str((today - pd.Timedelta(days=3)).date())
    end = end or str((today + pd.Timedelta(days=1)).date())
    total = 0
    for metric, ds in DATASETS.items():
        df = fetch_dataset(ds, start, end, metric)
        print(f"grid/{metric}: {len(df)} rows")
        if not dry_run and not df.empty:
            total += upsert(df)
    return total


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ingest Fingrid consumption + wind")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    run(a.start, a.end, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
