"""'Cheapest N hours tomorrow' and household savings — the PM / analytics angle."""

import pandas as pd


def cheapest_window(prices: pd.Series, hours: float = 3) -> dict:
    """Cheapest *contiguous* window of `hours` length.

    Works for 15-min or 60-min slots: slot length is inferred from the index.
    Returns start, end (exclusive) and average price.
    """
    prices = prices.sort_index()
    if len(prices) < 2:
        raise ValueError("need at least 2 price slots")
    slot = prices.index.to_series().diff().dropna().min()
    n = int(pd.Timedelta(hours=hours) / slot)
    if n > len(prices):
        raise ValueError("window longer than available prices")
    rolling = prices.rolling(n).mean()
    end_label = rolling.idxmin()
    end_pos = prices.index.get_loc(end_label)
    start = prices.index[end_pos - n + 1]
    return {
        "start": start,
        "end": end_label + slot,
        "avg_price": float(rolling.min()),
    }


def shift_savings(prices: pd.Series, kwh: float, hours: float = 3) -> float:
    """Saving (same unit as price * kWh) from running a `kwh` load in the cheapest window
    instead of at the day's average price."""
    best = cheapest_window(prices, hours)["avg_price"]
    return float((prices.mean() - best) * kwh)
