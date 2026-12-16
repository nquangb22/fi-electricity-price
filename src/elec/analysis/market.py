"""Everyday-view helpers for the dashboard: hourly averages, cheap/pricey levels, best times.

Pure functions (no DB, no Streamlit) so they can be tested on their own.
"""

from __future__ import annotations

import pandas as pd

from elec.analysis.cheapest import cheapest_window

TZ = "Europe/Helsinki"


def hourly_mean(prices: pd.Series, tz: str = TZ) -> pd.Series:
    """Average price per local hour. Buckets follow the wall clock, so a DST change gives a
    23- or 25-hour day instead of shifted hours."""
    if prices.empty:
        return pd.Series(dtype=float)
    return prices.sort_index().tz_convert(tz).resample("1h").mean().dropna()


def price_level(price: float, reference: float, band: float = 0.15,
                min_band: float = 5.0) -> str:
    """'cheap', 'normal' or 'pricey' compared with a reference price (EUR/MWh).

    Normal = within ±15 % of the reference, but at least ±5 EUR/MWh: on days when prices sit
    near zero (or below), a percentage alone would call every tiny wiggle cheap or pricey.
    """
    tolerance = max(abs(reference) * band, min_band)
    if price < reference - tolerance:
        return "cheap"
    if price > reference + tolerance:
        return "pricey"
    return "normal"


def best_time(prices: pd.Series, hours: float, earliest: int = 0, latest: int = 24,
              tz: str = TZ) -> dict | None:
    """Cheapest contiguous window that starts and ends between `earliest` and `latest` o'clock
    (local time), over all days in `prices`. None if no day has room for it.

    With the default 0–24 there is no restriction and the window may cross midnight.
    """
    if prices.empty:
        return None
    prices = prices.sort_index()
    if earliest <= 0 and latest >= 24:
        groups = [prices]
    else:
        local = prices.index.tz_convert(tz)
        keep = (local.hour >= earliest) & (local.hour < latest)
        # one group per day: a window must never jump from one evening to the next
        groups = [g for _, g in prices[keep].groupby(local[keep].date)]
    found = []
    for g in groups:
        try:
            found.append(cheapest_window(g, hours))
        except ValueError:   # too few hours left that day
            continue
    return min(found, key=lambda w: w["avg_price"]) if found else None
