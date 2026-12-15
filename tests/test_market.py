import pandas as pd
import pytest

from elec.analysis.market import day_stats, hourly_ladder, to_ohlc

TZ = "Europe/Helsinki"


def _day(day: str, values=None) -> pd.Series:
    start = pd.Timestamp(day).tz_localize(TZ)
    end = (pd.Timestamp(day) + pd.Timedelta(days=1)).tz_localize(TZ)   # calendar day, not 24 h
    idx = pd.date_range(start, end, freq="15min", inclusive="left").tz_convert("UTC")
    vals = values if values is not None else range(len(idx))
    return pd.Series(list(vals), index=idx, dtype=float)


def test_ohlc_takes_first_max_min_last_of_each_hour():
    s = _day("2026-12-07", [10, 30, 5, 20] * 24)
    c = to_ohlc(s)
    assert len(c) == 24
    first = c.iloc[0]
    assert (first["open"], first["high"], first["low"], first["close"]) == (10, 30, 5, 20)
    assert first["mean"] == pytest.approx(16.25)
    assert c.index[0] == pd.Timestamp("2026-12-07 00:00", tz=TZ)   # Helsinki wall clock


@pytest.mark.parametrize(("day", "slots", "candles"), [
    ("2026-03-29", 92, 23),    # spring forward: 03:00 → 04:00
    ("2026-10-25", 100, 25),   # fall back: 03:00–04:00 happens twice
])
def test_ohlc_follows_wall_clock_on_dst_days(day, slots, candles):
    s = _day(day)
    assert len(s) == slots
    c = to_ohlc(s)
    assert len(c) == candles
    assert c["open"].tolist() == sorted(c["open"].tolist())   # no hour merged or reordered


def test_day_stats():
    s = _day("2026-12-07", [-1.0, 4.0, 2.0, 3.0] * 24)
    st = day_stats(s)
    assert st["high"] == 4 and st["low"] == -1 and st["range"] == 5
    assert st["avg"] == pytest.approx(2.0)
    assert st["negative_slots"] == 24 and st["slots"] == 96
    assert day_stats(pd.Series(dtype=float)) == {}


def test_hourly_ladder_starts_at_current_hour_and_stops_at_published_data():
    s = _day("2026-12-07", [float(i // 4) for i in range(96)])      # price = hour number
    now = pd.Timestamp("2026-12-07 21:40", tz=TZ).tz_convert("UTC")
    lad = hourly_ladder(s, now, hours=12)
    assert list(lad.values) == [21.0, 22.0, 23.0]                     # only 3 hours left
    assert lad.index[0] == pd.Timestamp("2026-12-07 21:00", tz=TZ)
