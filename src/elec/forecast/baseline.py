"""Baseline forecasts. Any ML model must beat these, or it's not worth shipping."""

import pandas as pd


def seasonal_naive(prices: pd.Series, horizon: pd.DatetimeIndex, lag: str = "7D") -> pd.Series:
    """Forecast each target slot with the price at the same slot `lag` earlier (default: last week).

    prices: Series indexed by UTC timestamps.
    """
    shifted = horizon - pd.Timedelta(lag)
    values = prices.reindex(shifted).to_numpy()
    return pd.Series(values, index=horizon, name="forecast")


def mae(actual: pd.Series, forecast: pd.Series) -> float:
    aligned = pd.concat([actual, forecast], axis=1, join="inner").dropna()
    return float((aligned.iloc[:, 0] - aligned.iloc[:, 1]).abs().mean())
