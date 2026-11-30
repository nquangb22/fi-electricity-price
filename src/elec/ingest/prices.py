"""Pull Finnish day-ahead spot prices and upsert into spot_price.

Start with porssisahko.net (no key, easy JSON), switch to ENTSO-E for history/backfill.
TODO: verify endpoints and response fields against the current API docs before relying on them.
  - porssisahko.net:  https://api.porssisahko.net/v1/latest-prices.json
  - ENTSO-E:          https://web-api.tp.entsoe.eu/api  (documentType=A44, FI bidding zone 10YFI-1--------U)
Note: porssisahko returns c/kWh incl. VAT; ENTSO-E returns EUR/MWh excl. VAT. Normalise to EUR/MWh excl. VAT.
"""

import pandas as pd
import requests

PORSSISAHKO_URL = "https://api.porssisahko.net/v1/latest-prices.json"


def fetch_porssisahko() -> pd.DataFrame:
    resp = requests.get(PORSSISAHKO_URL, timeout=30)
    resp.raise_for_status()
    rows = resp.json()["prices"]
    df = pd.DataFrame(rows)
    # TODO: confirm field names + VAT handling
    df["ts_utc"] = pd.to_datetime(df["startDate"], utc=True)
    df["price_eur_mwh"] = df["price"] * 10  # c/kWh -> EUR/MWh (still incl. VAT!)
    df["source"] = "porssisahko"
    return df[["ts_utc", "price_eur_mwh", "source"]].sort_values("ts_utc")


def fetch_entsoe(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    raise NotImplementedError("Week 1: parse ENTSO-E XML (A44) for FI zone")


def upsert(df: pd.DataFrame) -> int:
    from sqlalchemy import text

    from elec.db.conn import get_engine

    sql = text(
        """
        INSERT INTO spot_price (ts_utc, price_eur_mwh, source)
        VALUES (:ts_utc, :price_eur_mwh, :source)
        ON CONFLICT (ts_utc) DO UPDATE
          SET price_eur_mwh = EXCLUDED.price_eur_mwh,
              source = EXCLUDED.source,
              fetched_at = now()
        """
    )
    with get_engine().begin() as conn:
        conn.execute(sql, df.to_dict("records"))
    return len(df)


if __name__ == "__main__":
    n = upsert(fetch_porssisahko())
    print(f"upserted {n} price rows")
