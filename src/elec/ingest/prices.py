"""Ingest Finnish day-ahead spot prices into spot_price.

Sources (priority high → low; a lower-priority source never overwrites a higher one)
- entsoe       EUR/MWh excl. VAT, full history, needs ENTSOE_API_KEY            (source of truth)
- sahkotin     EUR/MWh excl. VAT, no key, history since 2015, 15-min via `quarter`  (keyless backfill)
- porssisahko  c/kWh *incl.* VAT, no key, only ~today + tomorrow → converted back   (last resort)

Usage
    python -m elec.ingest.prices                          # auto: entsoe if key, else sahkotin
    python -m elec.ingest.prices --dry-run                # print, don't touch the DB
    python -m elec.ingest.prices --source sahkotin --start 2025-01-01      # keyless backfill
    python -m elec.ingest.prices --source entsoe --start 2025-12-01 --end 2026-12-08
"""

from __future__ import annotations

import argparse
import os
import sys

import pandas as pd
from dotenv import load_dotenv

load_dotenv()

# v1 returns hourly averages; v2 returns the official 15-min slots (checked 2026-12-13).
PORSSISAHKO_URL = os.environ.get(
    "PORSSISAHKO_URL", "https://api.porssisahko.net/v2/latest-prices.json"
)
SAHKOTIN_URL = os.environ.get("SAHKOTIN_URL", "https://sahkotin.fi/prices")
FI_VAT = 0.255  # Finnish VAT on electricity since 1 Sep 2024 — re-check if it changes

COLUMNS = ["ts_utc", "price_eur_mwh", "source"]
SOURCE_PRIORITY = {"entsoe": 3, "sahkotin": 2, "porssisahko": 1}


# ---------- parsing (pure, tested) ----------

def parse_porssisahko(payload: dict, vat: float = FI_VAT) -> pd.DataFrame:
    """porssisahko JSON → [ts_utc, price_eur_mwh (excl. VAT), source]."""
    rows = payload.get("prices") if isinstance(payload, dict) else None
    if not rows:
        raise ValueError("porssisahko payload has no 'prices' list — API format changed?")

    df = pd.DataFrame(rows)
    missing = {"price", "startDate"} - set(df.columns)
    if missing:
        raise ValueError(f"porssisahko entries missing fields: {sorted(missing)}")

    out = pd.DataFrame({
        "ts_utc": pd.to_datetime(df["startDate"], utc=True),
        # c/kWh incl. VAT → EUR/MWh excl. VAT   (1 c/kWh = 10 EUR/MWh)
        "price_eur_mwh": (df["price"].astype(float) * 10 / (1 + vat)).round(3),
        "source": "porssisahko",
    })
    return out.drop_duplicates("ts_utc").sort_values("ts_utc").reset_index(drop=True)


def parse_sahkotin(payload: dict) -> pd.DataFrame:
    """sahkotin.fi JSON ({"prices": [{"date", "value"}]}, EUR/MWh excl. VAT) → COLUMNS."""
    rows = payload.get("prices") if isinstance(payload, dict) else None
    if rows is None:
        raise ValueError("sahkotin payload has no 'prices' list — API format changed?")
    if not rows:
        return pd.DataFrame(columns=COLUMNS)
    df = pd.DataFrame(rows)
    missing = {"date", "value"} - set(df.columns)
    if missing:
        raise ValueError(f"sahkotin entries missing fields: {sorted(missing)}")
    out = pd.DataFrame({
        "ts_utc": pd.to_datetime(df["date"], utc=True),
        "price_eur_mwh": df["value"].astype(float).round(3),
        "source": "sahkotin",
    })
    return out.drop_duplicates("ts_utc").sort_values("ts_utc").reset_index(drop=True)


def validate(df: pd.DataFrame) -> pd.DataFrame:
    """Cheap sanity checks before anything hits the DB."""
    if df.empty:
        raise ValueError("no price rows")
    if df["ts_utc"].isna().any() or df["price_eur_mwh"].isna().any():
        raise ValueError("nulls in price data")
    if not df["ts_utc"].is_unique:
        raise ValueError("duplicate timestamps")
    # Nordic day-ahead price limits are roughly -500 … +4000 EUR/MWh; outside that = bug
    bad = df[(df["price_eur_mwh"] < -600) | (df["price_eur_mwh"] > 5000)]
    if not bad.empty:
        raise ValueError(f"implausible prices, e.g. {bad.iloc[0].to_dict()}")
    return df


# ---------- I/O ----------

def fetch_porssisahko() -> pd.DataFrame:
    from elec.ingest.http import get

    return parse_porssisahko(get(PORSSISAHKO_URL).json())


def fetch_sahkotin(start: str, end: str) -> pd.DataFrame:
    """[start, end) in UTC, 15-min slots. Pre-Oct-2025 hours come back repeated ×4."""
    from elec.ingest.http import get

    start_ts, end_ts = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    frames, chunk = [], start_ts
    while chunk < end_ts:                     # ~6 months per request keeps payloads small
        chunk_end = min(chunk + pd.Timedelta(days=180), end_ts)
        params = {
            "quarter": "",
            "start": chunk.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
            "end": chunk_end.strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        }
        frames.append(parse_sahkotin(get(SAHKOTIN_URL, params=params).json()))
        chunk = chunk_end
    df = pd.concat(frames, ignore_index=True)
    df = df[(df["ts_utc"] >= start_ts) & (df["ts_utc"] < end_ts)]
    return df.drop_duplicates("ts_utc").reset_index(drop=True)


QUARTER = pd.Timedelta(minutes=15)


def to_quarter_grid(df: pd.DataFrame) -> pd.DataFrame:
    """Store every price on the 15-min grid. Before 1 Oct 2025 ENTSO-E prices are hourly
    (PT60M) and apply to the whole hour, so each one is repeated for its 4 quarters
    (same as sahkotin's `quarter` output). A native 15-min price beats a spread-out one."""
    from elec.ingest.entsoe import _RES

    if df.empty:
        return df
    step = df["resolution"].map(_RES)
    reps = (step // QUARTER).astype(int)
    out = df.loc[df.index.repeat(reps)].assign(_step=step.loc[df.index.repeat(reps)])
    out["ts_utc"] = out["ts_utc"] + out.groupby(level=0).cumcount() * QUARTER
    return (out.sort_values(["ts_utc", "_step"])
               .drop_duplicates("ts_utc", keep="first")
               .drop(columns="_step")
               .reset_index(drop=True))


def fetch_entsoe(start: str, end: str) -> pd.DataFrame:
    from elec.ingest.entsoe import fetch_day_ahead

    df = to_quarter_grid(fetch_day_ahead(pd.Timestamp(start), pd.Timestamp(end)))
    df["source"] = "entsoe"
    return df[COLUMNS]


def upsert(df: pd.DataFrame, batch: int = 5000) -> int:
    from sqlalchemy import text

    from elec.db.conn import get_engine

    rank = " ".join(f"WHEN '{s}' THEN {p}" for s, p in SOURCE_PRIORITY.items())
    sql = text(
        f"""
        INSERT INTO spot_price (ts_utc, price_eur_mwh, source)
        VALUES (:ts_utc, :price_eur_mwh, :source)
        ON CONFLICT (ts_utc) DO UPDATE
          SET price_eur_mwh = EXCLUDED.price_eur_mwh,
              source        = EXCLUDED.source,
              fetched_at    = now()
          -- never let a lower-priority source overwrite a higher one (ENTSO-E wins)
          WHERE (CASE EXCLUDED.source {rank} ELSE 0 END)
             >= (CASE spot_price.source {rank} ELSE 0 END)
        """
    )
    records = df[COLUMNS].to_dict("records")
    with get_engine().begin() as conn:
        for i in range(0, len(records), batch):
            conn.execute(sql, records[i:i + batch])
    return len(records)


# ---------- CLI ----------

def run(source: str = "auto", start: str | None = None, end: str | None = None,
        dry_run: bool = False) -> pd.DataFrame:
    today = pd.Timestamp.now(tz="UTC").normalize()
    start = start or str((today - pd.Timedelta(days=3)).date())
    end = end or str((today + pd.Timedelta(days=3)).date())

    fetchers = {"entsoe": lambda: fetch_entsoe(start, end),
                "sahkotin": lambda: fetch_sahkotin(start, end),
                "porssisahko": fetch_porssisahko}
    if source == "auto":
        primary = "entsoe" if os.environ.get("ENTSOE_API_KEY") else "sahkotin"
        try:
            df, source = fetchers[primary](), primary
        except Exception as e:  # noqa: BLE001 — any failure → fall back, but say so loudly
            print(f"prices/{primary} FAILED ({e}); falling back to porssisahko", file=sys.stderr)
            df, source = fetchers["porssisahko"](), "porssisahko"
    else:
        df = fetchers[source]()

    df = validate(df)
    first, last = df["ts_utc"].min(), df["ts_utc"].max()
    print(f"prices/{source}: {len(df)} rows  {first} → {last}  "
          f"avg {df['price_eur_mwh'].mean():.2f} €/MWh")
    if dry_run:
        print(df.head(8).to_string(index=False))
    else:
        print(f"upserted {upsert(df)} rows")
    return df


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Ingest FI day-ahead prices")
    p.add_argument("--source", choices=["auto", "entsoe", "sahkotin", "porssisahko"],
                   default="auto")
    p.add_argument("--start", help="UTC date (default: today-3d); ignored by porssisahko")
    p.add_argument("--end", help="UTC date, exclusive (default: today+3d)")
    p.add_argument("--dry-run", action="store_true", help="print summary, don't write to DB")
    a = p.parse_args(argv)
    run(a.source, a.start, a.end, a.dry_run)
    return 0


if __name__ == "__main__":
    sys.exit(main())
