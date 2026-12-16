import pandas as pd
import pytest

from elec.analysis.market import best_time, hourly_mean, price_level

TZ = "Europe/Helsinki"


def _day(day: str, values=None) -> pd.Series:
    start = pd.Timestamp(day).tz_localize(TZ)
    end = (pd.Timestamp(day) + pd.Timedelta(days=1)).tz_localize(TZ)   # calendar day, not 24 h
    idx = pd.date_range(start, end, freq="15min", inclusive="left").tz_convert("UTC")
    vals = values if values is not None else range(len(idx))
    return pd.Series(list(vals), index=idx, dtype=float)


def _hourly(day: str, by_hour: dict[int, float], default: float = 100.0) -> pd.Series:
    return _day(day, [by_hour.get(i // 4, default) for i in range(96)])


def test_hourly_mean_averages_slots_on_the_helsinki_clock():
    h = hourly_mean(_day("2026-12-07", [10, 30, 5, 20] * 24))
    assert len(h) == 24
    assert h.iloc[0] == pytest.approx(16.25)
    assert h.index[0] == pd.Timestamp("2026-12-07 00:00", tz=TZ)
    assert hourly_mean(pd.Series(dtype=float)).empty


@pytest.mark.parametrize(("day", "slots", "hours"), [
    ("2026-03-29", 92, 23),    # spring forward: 03:00 → 04:00
    ("2026-10-25", 100, 25),   # fall back: 03:00–04:00 happens twice
])
def test_hourly_mean_follows_wall_clock_on_dst_days(day, slots, hours):
    s = _day(day)
    assert len(s) == slots
    h = hourly_mean(s)
    assert len(h) == hours
    assert h.is_monotonic_increasing   # no hour merged or reordered


@pytest.mark.parametrize(("price", "reference", "level"), [
    (80, 100, "cheap"), (90, 100, "normal"), (110, 100, "normal"), (120, 100, "pricey"),
    (1, 3, "normal"),       # near zero: 2 €/MWh apart is not a real difference
    (-10, 0, "cheap"), (-20, -30, "pricey"),   # negative reference keeps the right direction
])
def test_price_level(price, reference, level):
    assert price_level(price, reference) == level


def test_best_time_respects_allowed_hours():
    s = _hourly("2026-12-07", {3: 1.0, 19: 50.0})        # night is cheapest, but not for a sauna
    w = best_time(s, 1, earliest=16, latest=23)
    assert w["start"] == pd.Timestamp("2026-12-07 19:00", tz=TZ)
    assert best_time(s, 1)["start"] == pd.Timestamp("2026-12-07 03:00", tz=TZ)


def test_best_time_restricted_window_never_spans_two_days():
    # cheapest slots: last allowed hour of Monday and first allowed hour of Tuesday
    s = pd.concat([_hourly("2026-12-07", {22: 1.0}), _hourly("2026-12-08", {16: 1.0})])
    w = best_time(s, 2, earliest=16, latest=23)
    assert w["end"] - w["start"] == pd.Timedelta(hours=2)
    assert w["avg_price"] == pytest.approx(50.5)


def test_best_time_unrestricted_may_cross_midnight():
    s = pd.concat([_hourly("2026-12-07", {23: 1.0}), _hourly("2026-12-08", {0: 1.0})])
    assert best_time(s, 2)["start"] == pd.Timestamp("2026-12-07 23:00", tz=TZ)


def test_best_time_skips_days_without_enough_hours_left():
    monday, tuesday = _hourly("2026-12-07", {22: 1.0}), _hourly("2026-12-08", {18: 40.0})
    late = monday[monday.index >= pd.Timestamp("2026-12-07 22:30", tz=TZ)]
    assert best_time(late, 1.5, earliest=16, latest=23) is None
    assert best_time(pd.Series(dtype=float), 1) is None
    w = best_time(pd.concat([late, tuesday]), 1, earliest=16, latest=23)
    assert w["start"] == pd.Timestamp("2026-12-08 18:00", tz=TZ)
