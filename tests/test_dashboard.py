"""Runs the whole dashboard script against fake data (no DB, no network)."""

from pathlib import Path

import numpy as np
import pandas as pd
import pytest

pytest.importorskip("plotly")
st = pytest.importorskip("streamlit")
from streamlit.testing.v1 import AppTest

from elec.db import conn, queries

APP = str(Path(__file__).parents[1] / "dashboard" / "app.py")
TZ = "Europe/Helsinki"
MODEL = queries.FORECAST_MODEL


def _prices(end: pd.Timestamp) -> pd.Series:
    idx = pd.date_range(end - pd.Timedelta(days=33), end, freq="15min", inclusive="left")
    return pd.Series(80 + 40 * np.sin(np.arange(len(idx)) / 96 * 2 * np.pi), index=idx)


def _forecasts(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    idx = pd.date_range(start, end, freq="15min", inclusive="left")
    return pd.concat([pd.DataFrame({"target_ts_utc": idx, "model": m, "price_eur_mwh": v,
                                    "issued_at": start})
                      for m, v in [(MODEL, 70.0), (f"{MODEL}_p10", 50.0), (f"{MODEL}_p90", 90.0),
                                   ("naive_1d", 60.0), ("seasonal_naive", 65.0)]])


@pytest.fixture
def run(monkeypatch):
    def _run(prices: pd.Series, forecasts: pd.DataFrame) -> AppTest:
        st.cache_data.clear()
        st.cache_resource.clear()
        monkeypatch.setattr(conn, "get_engine", lambda: None)
        monkeypatch.setattr(queries, "load_prices", lambda a, b, engine=None:
                            prices[(prices.index >= a) & (prices.index < b)])
        monkeypatch.setattr(queries, "load_forecasts", lambda a, b, engine=None: forecasts)
        monkeypatch.setattr(queries, "last_updated", lambda engine=None: {
            "fetched": prices.index[-1], "last_slot": prices.index[-1]})
        return AppTest.from_file(APP, default_timeout=60).run()
    return _run


def _midnight(days: int) -> pd.Timestamp:
    """Start of the Helsinki day `days` from today, in UTC."""
    day = pd.Timestamp.now(tz=TZ).tz_localize(None).normalize() + pd.Timedelta(days=days)
    return day.tz_localize(TZ).tz_convert("UTC")


def _text(app: AppTest) -> str:
    return " ".join(m.value for m in [*app.markdown, *app.caption])


def test_before_tomorrows_prices_are_out(run):
    # like the real data: the CET market day already covers tomorrow's first Helsinki hour,
    # which overlaps the forecast
    app = run(_prices(_midnight(1) + pd.Timedelta(hours=1)), _forecasts(_midnight(-14), _midnight(2)))
    assert not app.exception
    assert "Faded bars: forecast" in _text(app)


def test_after_tomorrows_prices_are_out(run):
    app = run(_prices(_midnight(2)), _forecasts(_midnight(-14), _midnight(3)))
    assert not app.exception
    assert "Faded bars: forecast" not in _text(app)
    assert "a month" in _text(app)


def test_headline_agrees_with_the_hourly_bar(run):
    """One cheap 15-min slot inside an average hour is not 'Electricity is cheap'."""
    prices = _prices(_midnight(2))
    prices[:] = 100.0
    prices[prices.index == pd.Timestamp.now(tz="UTC").floor("15min")] = 80.0    # hour mean: 95
    app = run(prices, _forecasts(_midnight(-14), _midnight(3)))
    assert "Electricity is near average" in _text(app)


def test_without_any_forecast(run):
    empty = pd.DataFrame(columns=["target_ts_utc", "model", "issued_at", "price_eur_mwh"])
    empty["target_ts_utc"] = pd.to_datetime(empty["target_ts_utc"], utc=True)
    app = run(_prices(_midnight(1)), empty)
    assert not app.exception


def test_stale_data_shows_a_warning_instead_of_old_prices(run):
    app = run(_prices(_midnight(-1)), _forecasts(_midnight(-14), _midnight(0)))
    assert not app.exception
    assert "Today's prices are missing" in app.warning[0].value
