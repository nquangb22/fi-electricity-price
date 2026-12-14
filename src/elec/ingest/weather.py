"""FMI open data (no key): hourly temperature + wind → weather_obs.

Cold = high demand, windy = cheap power. Stations:
- Helsinki-Vantaa airport (fmisid 100968): temperature where most of the load is
- Kemi Ajos (fmisid 101846): coastal wind, close to the big wind farms in the north

API: WFS stored query `fmi::observations::weather::hourly::simple`; ≤ 744 h per request.

Usage
    python -m elec.ingest.weather                       # last 3 days
    python -m elec.ingest.weather --start 2025-01-01    # backfill
"""

from __future__ import annotations

import argparse
import math
import sys
import xml.etree.ElementTree as ET

import pandas as pd

WFS_URL = "https://opendata.fmi.fi/wfs"
QUERY = "fmi::observations::weather::hourly::simple"
STATIONS = {"helsinki_vantaa": 100968, "kemi_ajos": 101846}
PARAMS = {"TA_PT1H_AVG": "temp_c", "WS_PT1H_AVG": "wind_ms"}
MAX_HOURS = 744
COLUMNS = ["ts_utc", "station", "metric", "value"]


def parse_wfs(xml: str | bytes, station: str) -> pd.DataFrame:
    """FMI 'simple' WFS response → long rows [ts_utc, station, metric, value]; NaNs dropped."""
    root = ET.fromstring(xml)
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    if root.tag == "ExceptionReport":
        msg = " ".join(t.text or "" for t in root.iter("ExceptionText"))
        raise RuntimeError(f"FMI error: {msg.strip()}")

    rows = []
    for el in root.iter("BsWfsElement"):
        name = el.findtext("ParameterName")
        value = float(el.findtext("ParameterValue"))
        if name not in PARAMS or math.isnan(value):
            continue
        rows.append({"ts_utc": el.findtext("Time"), "station": station,
                     "metric": PARAMS[name], "value": value})
    df = pd.DataFrame(rows, columns=COLUMNS)
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
    return df.drop_duplicates(["ts_utc", "station", "metric"]).reset_index(drop=True)


def fetch_observations(station: str, start: str, end: str) -> pd.DataFrame:
    from elec.ingest.http import get

    start_ts, end_ts = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    end_ts = min(end_ts, pd.Timestamp.now(tz="UTC").floor("h"))
    frames, chunk = [], start_ts
    while chunk < end_ts:
        chunk_end = min(chunk + pd.Timedelta(hours=MAX_HOURS - 24), end_ts)
        params = {
            "service": "WFS", "version": "2.0.0", "request": "getFeature",
            "storedquery_id": QUERY, "fmisid": STATIONS[station],
            "parameters": ",".join(PARAMS),
            "starttime": chunk.strftime("%Y-%m-%dT%H:%M:%SZ"),
            "endtime": chunk_end.strftime("%Y-%m-%dT%H:%M:%SZ"),
        }
        frames.append(parse_wfs(get(WFS_URL, params=params, ok_status=(400,)).content, station))
        chunk = chunk_end
    if not frames:
        return pd.DataFrame(columns=COLUMNS)
    return pd.concat(frames, ignore_index=True).drop_duplicates(["ts_utc", "station", "metric"])


def upsert(df: pd.DataFrame, batch: int = 5000) -> int:
    from sqlalchemy import text

    from elec.db.conn import get_engine

    sql = text("""
        INSERT INTO weather_obs (ts_utc, station, metric, value)
        VALUES (:ts_utc, :station, :metric, :value)
        ON CONFLICT (ts_utc, station, metric) DO UPDATE SET value = EXCLUDED.value
    """)
    records = df[COLUMNS].to_dict("records")
    with get_engine().begin() as conn:
        for i in range(0, len(records), batch):
            conn.execute(sql, records[i:i + batch])
    return len(records)


def run(start: str | None = None, end: str | None = None, dry_run: bool = False) -> int:
    today = pd.Timestamp.now(tz="UTC").normalize()
    start = start or str((today - pd.Timedelta(days=3)).date())
    end = end or str((today + pd.Timedelta(days=1)).date())
    total = 0
    for station in STATIONS:
        df = fetch_observations(station, start, end)
        print(f"weather/{station}: {len(df)} rows")
        if not dry_run and not df.empty:
            total += upsert(df)
    return total


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ingest FMI weather observations")
    p.add_argument("--start")
    p.add_argument("--end")
    p.add_argument("--dry-run", action="store_true")
    a = p.parse_args(argv)
    run(a.start, a.end, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
