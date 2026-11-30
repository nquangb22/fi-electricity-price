import pandas as pd
import pytest

from elec.analysis.cheapest import cheapest_window, shift_savings
from elec.forecast.baseline import mae, seasonal_naive


def _series(values, freq="15min"):
    idx = pd.date_range("2026-12-01", periods=len(values), freq=freq, tz="UTC")
    return pd.Series(values, index=idx, dtype=float)


def test_cheapest_window_hourly():
    s = _series([50, 40, 10, 5, 8, 60, 70], freq="1h")
    w = cheapest_window(s, hours=3)
    assert w["start"] == s.index[2]
    assert w["end"] == s.index[5]
    assert w["avg_price"] == pytest.approx((10 + 5 + 8) / 3)


def test_cheapest_window_15min_slots():
    vals = [100] * 8 + [1] * 12 + [100] * 8   # 3h cheap block = 12 quarter-hours
    s = _series(vals)
    w = cheapest_window(s, hours=3)
    assert w["start"] == s.index[8]
    assert w["avg_price"] == pytest.approx(1)


def test_window_too_long():
    with pytest.raises(ValueError):
        cheapest_window(_series([1, 2, 3], freq="1h"), hours=5)


def test_shift_savings_positive():
    s = _series([10, 10, 100, 100], freq="1h")
    assert shift_savings(s, kwh=10, hours=2) > 0


def test_seasonal_naive_uses_last_week():
    s = _series(range(24 * 8), freq="1h")
    horizon = s.index[-24:]
    f = seasonal_naive(s, horizon, lag="7D")
    assert f.iloc[0] == s.loc[horizon[0] - pd.Timedelta("7D")]
    assert mae(s.reindex(horizon), f) == pytest.approx(168)
