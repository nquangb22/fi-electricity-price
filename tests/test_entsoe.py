from pathlib import Path

import pandas as pd
import pytest

from elec.ingest.entsoe import EntsoeError, parse_a44

FIXTURE = (Path(__file__).parent / "fixtures" / "entsoe_a44.xml").read_bytes()


def test_parses_15min_and_forward_fills_omitted_point():
    df = parse_a44(FIXTURE)
    first_hour = df[df["ts_utc"] < pd.Timestamp("2026-12-07T00:00Z")]
    assert list(first_hour["price_eur_mwh"]) == [40.5, 38.0, 38.0, -1.25]
    assert (first_hour["resolution"] == "PT15M").all()


def test_finest_resolution_wins_and_coarser_fills_the_rest():
    df = parse_a44(FIXTURE)
    # 23:00 exists at both resolutions → PT15M value kept
    assert df.loc[df["ts_utc"] == pd.Timestamp("2026-12-06T23:00Z"), "price_eur_mwh"].item() == 40.5
    # 00:00 only exists at PT60M
    row = df[df["ts_utc"] == pd.Timestamp("2026-12-07T00:00Z")]
    assert row["price_eur_mwh"].item() == 55.0
    assert row["resolution"].item() == "PT60M"
    assert df["ts_utc"].is_unique
    assert str(df["ts_utc"].dt.tz) == "UTC"


def test_error_document_raises():
    xml = b"""<Acknowledgement_MarketDocument xmlns="urn:iec62325.351:tc57wg16:451-1:acknowledgementdocument:7:0">
      <Reason><code>999</code><text>No matching data found</text></Reason>
    </Acknowledgement_MarketDocument>"""
    with pytest.raises(EntsoeError, match="No matching data"):
        parse_a44(xml)


def test_hourly_prices_are_spread_over_their_four_quarters():
    from elec.ingest.prices import to_quarter_grid

    df = to_quarter_grid(parse_a44(FIXTURE))
    assert df["ts_utc"].is_unique
    assert (df["ts_utc"].diff().dropna() == pd.Timedelta(minutes=15)).all()  # no gaps
    hour = df[(df["ts_utc"] >= pd.Timestamp("2026-12-07T00:00Z"))
              & (df["ts_utc"] < pd.Timestamp("2026-12-07T01:00Z"))]
    assert list(hour["price_eur_mwh"]) == [55.0] * 4
    # the hour that also has native 15-min prices keeps them
    first = df[df["ts_utc"] < pd.Timestamp("2026-12-07T00:00Z")]
    assert list(first["price_eur_mwh"]) == [40.5, 38.0, 38.0, -1.25]
