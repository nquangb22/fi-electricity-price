from pathlib import Path

import pandas as pd
import pytest

from elec.ingest.grid import parse_fingrid
from elec.ingest.weather import parse_wfs

# Recorded FMI response (Helsinki-Vantaa, 2 hours); one wind value set to NaN to mimic a gap.
FMI = (Path(__file__).parent / "fixtures" / "fmi_hourly.xml").read_bytes()


def test_fmi_parses_long_rows_and_drops_nan():
    df = parse_wfs(FMI, "helsinki_vantaa")
    assert set(df["metric"]) == {"temp_c", "wind_ms"}
    assert (df["station"] == "helsinki_vantaa").all()
    assert len(df) == 3                                  # 4 values, 1 NaN dropped
    t0 = df[(df["ts_utc"] == pd.Timestamp("2026-12-01T00:00Z")) & (df["metric"] == "temp_c")]
    assert t0["value"].item() == 3.3
    assert str(df["ts_utc"].dt.tz) == "UTC"


def test_fmi_exception_report_raises():
    xml = b"""<ExceptionReport xmlns="http://www.opengis.net/ows/1.1"><Exception>
      <ExceptionText>Too long time interval requested!</ExceptionText></Exception>
    </ExceptionReport>"""
    with pytest.raises(RuntimeError, match="Too long"):
        parse_wfs(xml, "x")


def test_fingrid_resamples_3min_to_15min():
    start = pd.Timestamp("2026-12-01T00:00Z")
    rows = [{"datasetId": 181, "startTime": (start + pd.Timedelta(minutes=3 * i)).isoformat(),
             "value": float(i)} for i in range(10)]           # 30 minutes of 3-min data
    df = parse_fingrid({"data": rows}, "wind_mw")
    assert list(df["ts_utc"]) == [start, start + pd.Timedelta(minutes=15)]
    assert list(df["value"]) == [2.0, 7.0]                    # mean of 0..4, 5..9
    assert (df["metric"] == "wind_mw").all()


def test_fingrid_rejects_changed_format():
    with pytest.raises(ValueError, match="no 'data'"):
        parse_fingrid({"rows": []}, "x")
    with pytest.raises(ValueError, match="missing fields"):
        parse_fingrid({"data": [{"time": "x"}]}, "x")


def test_fingrid_follows_pages_without_next_page(monkeypatch):
    """Real API: only page 1 has nextPage/lastPage; later pages just have currentPage."""
    from elec.ingest import grid, http

    monkeypatch.setattr(grid, "PAGE_SIZE", 2)
    monkeypatch.setattr(grid.time, "sleep", lambda s: None)
    t = pd.date_range("2026-12-01", periods=5, freq="15min", tz="UTC")
    pages = {
        1: {"data": [{"startTime": t[0].isoformat(), "value": 1}, {"startTime": t[1].isoformat(), "value": 2}],
            "pagination": {"nextPage": 2, "lastPage": 3, "currentPage": 1}},
        2: {"data": [{"startTime": t[2].isoformat(), "value": 3}, {"startTime": t[3].isoformat(), "value": 4}],
            "pagination": {"currentPage": 2}},
        3: {"data": [{"startTime": t[4].isoformat(), "value": 5}], "pagination": {"currentPage": 3}},
    }
    calls = []

    class Resp:
        def __init__(self, j):
            self._j = j

        def json(self):
            return self._j

    def fake_get(url, params=None, headers=None, **kw):
        calls.append(params["page"])
        return Resp(pages[params["page"]])

    monkeypatch.setattr(http, "get", fake_get)
    df = grid.fetch_dataset(124, "2026-12-01", "2026-12-02", "consumption_mw", api_key="k")
    assert calls == [1, 2, 3]
    assert list(df["value"]) == [1, 2, 3, 4, 5]
