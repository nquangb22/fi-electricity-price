"""The daily run must not look successful when tomorrow's prices are missing."""

import pandas as pd
import pytest

from elec import pipeline
from elec.db.queries import helsinki_day_bounds


def ts(s: str) -> pd.Timestamp:
    return pd.Timestamp(s, tz="UTC")


@pytest.fixture
def db(monkeypatch):
    """Fake spot_price: prices exist for every slot before db["until"]."""
    state = {"until": ts("2026-12-18 23:00")}

    def load_day(day):
        start, end = helsinki_day_bounds(day)
        idx = pd.date_range(start, end, freq="15min", inclusive="left")
        return pd.Series(50.0, index=idx[idx < state["until"]])

    monkeypatch.setattr(pipeline.queries, "load_day", load_day)
    monkeypatch.delenv("GITHUB_ACTIONS", raising=False)
    return state


def test_early_run_only_warns(db, capsys):
    # what happened on 18 Dec 2026: started 10:30 UTC, the next day only had its first 4 slots
    pipeline.check_tomorrow(ts("2026-12-18 10:30"))
    out = capsys.readouterr().out
    assert "WARNING: prices for 2026-12-19 are incomplete: 4 of 96 slots" in out
    assert "10:30 UTC" in out


def test_warning_is_shown_on_the_github_run_page(db, capsys, monkeypatch):
    monkeypatch.setenv("GITHUB_ACTIONS", "true")
    pipeline.check_tomorrow(ts("2026-12-18 10:30"))
    assert capsys.readouterr().out.startswith("::warning::")     # must be at the line start


@pytest.mark.parametrize("now", ["2026-12-18 12:30", "2026-12-18 19:47"])
def test_fails_once_prices_are_due(db, now):
    with pytest.raises(RuntimeError, match="2026-12-19 are incomplete: 4 of 96"):
        pipeline.check_tomorrow(ts(now))


# 23:30 UTC is already the next day in Helsinki, but the day after that isn't published yet
@pytest.mark.parametrize("now", ["2026-12-18 12:30", "2026-12-18 23:30"])
def test_passes_when_tomorrow_is_complete(db, capsys, now):
    db["until"] = ts("2026-12-19 23:00")
    pipeline.check_tomorrow(ts(now))
    assert "all 96 slots" in capsys.readouterr().out


@pytest.mark.parametrize("now, until, slots", [
    ("2027-03-27 13:00", "2027-03-28 22:00", 92),
    ("2026-10-24 13:00", "2026-10-25 23:00", 100),
])
def test_dst_days(db, capsys, now, until, slots):
    db["until"] = ts(until)
    pipeline.check_tomorrow(ts(now))
    assert f"all {slots} slots" in capsys.readouterr().out
    db["until"] -= pd.Timedelta(hours=3)
    with pytest.raises(RuntimeError, match=f"of {slots} slots"):
        pipeline.check_tomorrow(ts(now))


@pytest.mark.parametrize("now, code", [("2026-12-18 10:30", 0), ("2026-12-18 12:31", 1)])
def test_run_exit_code_and_other_steps_still_run(db, monkeypatch, now, code):
    ran = []
    monkeypatch.setattr(pipeline, "ensure_schema", lambda: None)
    for name in ("prices", "weather", "weather_forecast", "grid"):
        monkeypatch.setattr(getattr(pipeline, name), "run",
                            lambda start=None, name=name: ran.append(name))
    monkeypatch.setattr(pipeline.model, "predict_next", lambda: ran.append("forecast"))
    monkeypatch.setattr(pipeline.pd.Timestamp, "now", lambda tz=None: ts(now), raising=False)
    assert pipeline.main([]) == code
    assert ran == ["prices", "weather", "weather_forecast", "grid", "forecast"]
