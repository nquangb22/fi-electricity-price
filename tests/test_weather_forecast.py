import pandas as pd
import pytest

from elec.ingest import weather_forecast as wf


def _payload(value=5.0, wind_unit="m/s"):
    cols = {f"{v}_previous_day{n}": [value + n, None] for v in wf.VARIABLES.values()
            for n in wf.LEADS}
    units = {c: wind_unit if c.startswith("wind") else "°C" for c in cols}
    loc = {"hourly": {"time": ["2026-12-01T00:00", "2026-12-01T01:00"], **cols},
           "hourly_units": units}
    return [loc] * len(wf.POINTS)


def test_parse_keeps_lead_and_drops_missing():
    df = wf.parse(_payload())
    series = sum(len(p[2]) for p in wf.POINTS.values())
    assert len(df) == series * len(wf.LEADS)               # second hour is missing everywhere
    assert set(df["ts_utc"]) == {pd.Timestamp("2026-12-01T00:00Z")}
    assert set(zip(df["lead_days"], df["value"], strict=True)) == {(2, 7.0), (3, 8.0)}


def test_parse_rejects_wrong_units_and_locations():
    with pytest.raises(ValueError, match="unit"):
        wf.parse(_payload(wind_unit="km/h"))
    with pytest.raises(ValueError, match="locations"):
        wf.parse(_payload()[:2])


def test_fetch_splits_long_ranges_without_gaps(monkeypatch):
    from elec.ingest import http

    asked = []

    class Resp:
        def json(self):
            return _payload()

    monkeypatch.setattr(wf.time, "sleep", lambda s: None)
    monkeypatch.setattr(http, "get", lambda url, params, **kw:
                        asked.append((params["start_date"], params["end_date"])) or Resp())
    wf.fetch("2025-01-01", "2025-06-29")
    assert asked == [("2025-01-01", "2025-03-31"), ("2025-04-01", "2025-06-29")]
