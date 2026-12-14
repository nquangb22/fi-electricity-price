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


def test_cheapest_slots_non_contiguous():
    from elec.analysis.cheapest import cheapest_slots

    s = _series([5, 50, 1, 60, 2, 70], freq="1h")
    r = cheapest_slots(s, hours=3)
    assert r["slots"] == [s.index[0], s.index[2], s.index[4]]
    assert r["avg_price"] == pytest.approx(8 / 3)


def test_consumer_price_conversion():
    from elec.analysis.cheapest import to_consumer_c_kwh

    assert to_consumer_c_kwh(100) == pytest.approx(12.55)    # 100 €/MWh = 10 c/kWh + 25.5 %


def test_monthly_savings_uses_helsinki_days_and_vat():
    from elec.analysis.cheapest import monthly_savings

    # two full Helsinki days: 21 h at 100 €/MWh, 3 h at 0 €/MWh
    idx = pd.date_range("2026-12-01 00:00", periods=2 * 96, freq="15min", tz="Europe/Helsinki")
    vals = [0.0 if (ts.hour < 3) else 100.0 for ts in idx]
    s = pd.Series(vals, index=idx.tz_convert("UTC"))
    r = monthly_savings(s, kwh_per_day=10, hours=3)
    assert r["days_used"] == 2
    day_avg = 100 * 21 / 24
    assert r["eur_per_day"] == pytest.approx(day_avg * 10 / 1000 * 1.255)
    assert r["eur_per_month"] == pytest.approx(r["eur_per_day"] * 30)


def test_cheapest_window_on_dst_day_100_slots():
    # 25 Oct 2026: clocks go back, Helsinki day has 25 h = 100 quarter-hours
    from elec.db.queries import helsinki_day_bounds

    start, end = helsinki_day_bounds("2026-10-25")
    idx = pd.date_range(start, end, freq="15min", inclusive="left")
    assert len(idx) == 100
    s = pd.Series(range(100, 0, -1), index=idx, dtype=float)    # cheapest at the very end
    w = cheapest_window(s, hours=3)
    assert w["end"] == end
