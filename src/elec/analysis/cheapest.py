"""'Cheapest N hours tomorrow' and household savings — the PM / analytics angle.

Prices in: EUR/MWh excl. VAT (wholesale). Money out: EUR incl. VAT, because that's what the
household pays. Transfer fees and electricity tax are flat per kWh, so they cancel out when
you only *move* consumption — the saving is the wholesale spread plus VAT on it.
"""

import pandas as pd

FI_VAT = 0.255
TZ = "Europe/Helsinki"


def to_consumer_c_kwh(eur_mwh, vat: float = FI_VAT):
    """EUR/MWh excl. VAT → c/kWh incl. VAT (energy part only, no margin/transfer/tax)."""
    return eur_mwh / 10 * (1 + vat)


def _slot(prices: pd.Series) -> pd.Timedelta:
    return prices.index.to_series().diff().dropna().min()


def cheapest_window(prices: pd.Series, hours: float = 3) -> dict:
    """Cheapest *contiguous* window of `hours` length.

    Works for 15-min or 60-min slots: slot length is inferred from the index.
    Returns start, end (exclusive) and average price.
    """
    prices = prices.sort_index()
    if len(prices) < 2:
        raise ValueError("need at least 2 price slots")
    slot = _slot(prices)
    n = int(pd.Timedelta(hours=hours) / slot)
    if n < 1:
        raise ValueError("window shorter than one slot")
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


def cheapest_slots(prices: pd.Series, hours: float = 3) -> dict:
    """Cheapest *non-contiguous* slots adding up to `hours` (for loads that can pause, FR-26)."""
    prices = prices.sort_index()
    if len(prices) < 2:
        raise ValueError("need at least 2 price slots")
    n = int(pd.Timedelta(hours=hours) / _slot(prices))
    if n < 1 or n > len(prices):
        raise ValueError("hours out of range for available prices")
    picked = prices.nsmallest(n).sort_index()
    return {"slots": list(picked.index), "avg_price": float(picked.mean())}


def shift_savings(prices: pd.Series, kwh: float, hours: float = 3) -> float:
    """Saving (same unit as price * kWh) from running a `kwh` load in the cheapest window
    instead of at the day's average price."""
    best = cheapest_window(prices, hours)["avg_price"]
    return float((prices.mean() - best) * kwh)


def monthly_savings(prices: pd.Series, kwh_per_day: float, hours: float = 3,
                    vat: float = FI_VAT, min_slots_per_day: int = 80) -> dict:
    """Average saving of running `kwh_per_day` in each day's cheapest `hours` window instead of
    at a flat (day-average) price, scaled to a 30-day month (FR-25).

    prices: UTC-indexed EUR/MWh excl. VAT covering several days. Days are Helsinki days;
    incomplete days are skipped. Returns EUR incl. VAT.
    """
    local = prices.tz_convert(TZ)
    daily = []
    for day, p in local.groupby(local.index.date):
        if len(p) < min_slots_per_day:
            continue
        best = cheapest_window(p, hours)["avg_price"]
        daily.append({
            "day": day,
            "avg_price": float(p.mean()),
            "best_price": best,
            "saving_eur": (p.mean() - best) * kwh_per_day / 1000 * (1 + vat),
        })
    if not daily:
        raise ValueError("no complete days in the given prices")
    df = pd.DataFrame(daily)
    per_day = float(df["saving_eur"].mean())
    return {
        "days_used": len(df),
        "eur_per_day": per_day,
        "eur_per_month": per_day * 30,
        "avg_price_eur_mwh": float(df["avg_price"].mean()),
        "avg_best_window_eur_mwh": float(df["best_price"].mean()),
        "daily": df,
    }
