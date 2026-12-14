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
