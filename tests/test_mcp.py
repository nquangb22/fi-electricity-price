import pandas as pd
import pytest

pytest.importorskip("mcp")
from elec.mcp_server import server


@pytest.fixture
def fake_db(monkeypatch):
    def load_day(day, engine=None):
        if pd.Timestamp(day) != pd.Timestamp("2026-12-14"):
            return pd.Series(dtype=float)
        idx = model_idx()
        vals = [100.0] * len(idx)
        vals[8:20] = [10.0] * 12                              # 02:00–05:00 cheap
        return pd.Series(vals, index=idx)

    monkeypatch.setattr(server.queries, "load_day", load_day)


def model_idx():
    from elec.forecast.model import target_index
    return target_index("2026-12-14")


def test_get_prices_returns_local_time_and_consumer_price(fake_db):
    r = server.get_prices("2026-12-14")
    rows = r["prices"]
    assert r["slots"] == len(rows) == 96
    assert rows[0]["ts"].startswith("2026-12-14T00:00:00+02:00")
    assert rows[0]["price_c_kwh_incl_vat"] == pytest.approx(12.55)


def test_cheapest_hours(fake_db):
    r = server.cheapest_hours("2026-12-14", hours=3)
    assert r["start"].startswith("2026-12-14T02:00") and r["end"].startswith("2026-12-14T05:00")
    assert r["avg_price_eur_mwh"] == 10.0
    r2 = server.cheapest_hours("2026-12-14", hours=1, contiguous=False)
    assert len(r2["slots"]) == 4


def test_readable_errors(fake_db):
    with pytest.raises(ValueError, match="not published yet"):
        server.cheapest_hours("2099-01-01")
    with pytest.raises(ValueError, match="can't read day"):
        server.get_prices("next friday")
    with pytest.raises(ValueError, match="hours must be"):
        server.cheapest_hours("2026-12-14", hours=30)
