"""Market-view helpers for the dashboard: OHLC candles from 15-min prices and day statistics.

Pure functions (no DB, no Streamlit) so they can be tested on their own.
"""

from __future__ import annotations

import pandas as pd

TZ = "Europe/Helsinki"
OHLC_COLUMNS = ["open", "high", "low", "close", "mean"]


def to_ohlc(prices: pd.Series, freq: str = "1h", tz: str = TZ) -> pd.DataFrame:
    """Candles in Helsinki local time: open = first slot of the bucket, high, low,
    close = last slot, mean = average. Buckets follow the wall clock, so a DST
    change gives a 23- or 25-candle day instead of shifted hours."""
    if prices.empty:
        return pd.DataFrame(columns=OHLC_COLUMNS)
    local = prices.sort_index().tz_convert(tz)
    out = local.resample(freq).agg(["first", "max", "min", "last", "mean"]).dropna()
    out.columns = OHLC_COLUMNS
    return out


def day_stats(prices: pd.Series) -> dict:
    """Summary of one day's slots (same unit as the input)."""
    if prices.empty:
        return {}
    s = prices.sort_index()
    return {
        "open": float(s.iloc[0]), "close": float(s.iloc[-1]),
        "high": float(s.max()), "low": float(s.min()), "avg": float(s.mean()),
        "range": float(s.max() - s.min()), "std": float(s.std(ddof=0)),
        "negative_slots": int((s < 0).sum()), "slots": len(s),
        "high_at": s.idxmax(), "low_at": s.idxmin(),
    }


def hourly_ladder(prices: pd.Series, start_utc: pd.Timestamp, hours: int = 12,
                  tz: str = TZ) -> pd.Series:
    """Hourly average price for the next `hours` local hours starting with the hour that
    contains `start_utc`. Only hours with published prices are returned."""
    if prices.empty:
        return pd.Series(dtype=float)
    first = start_utc.tz_convert(tz).floor("1h")
    ohlc = to_ohlc(prices[prices.index >= first.tz_convert("UTC")], "1h", tz)
    return ohlc["mean"].iloc[:hours]
