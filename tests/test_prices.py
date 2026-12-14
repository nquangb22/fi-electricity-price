import pandas as pd
import pytest

from elec.ingest.prices import parse_porssisahko, validate

PAYLOAD = {
    "prices": [  # newest first, like the real API tends to return
        {"price": 12.55, "startDate": "2026-12-07T00:15:00.000Z", "endDate": "2026-12-07T00:30:00.000Z"},
        {"price": 2.51, "startDate": "2026-12-07T00:00:00.000Z", "endDate": "2026-12-07T00:15:00.000Z"},
        {"price": -0.5, "startDate": "2026-12-06T23:45:00.000Z", "endDate": "2026-12-07T00:00:00.000Z"},
    ]
}


def test_parse_converts_ckwh_incl_vat_to_eur_mwh_excl_vat():
    df = parse_porssisahko(PAYLOAD)
    assert list(df["ts_utc"]) == sorted(df["ts_utc"])
    # 2.51 c/kWh incl 25.5% VAT → 20.0 EUR/MWh excl VAT
    assert df.loc[df["ts_utc"] == pd.Timestamp("2026-12-07T00:00Z"), "price_eur_mwh"].item() == pytest.approx(20.0)
    assert (df["source"] == "porssisahko").all()


def test_parse_rejects_changed_format():
    with pytest.raises(ValueError, match="no 'prices'"):
        parse_porssisahko({"data": []})
    with pytest.raises(ValueError, match="missing fields"):
        parse_porssisahko({"prices": [{"value": 1, "start": "x"}]})


def test_validate_catches_garbage():
    good = parse_porssisahko(PAYLOAD)
    validate(good)
    bad = good.copy()
    bad.loc[0, "price_eur_mwh"] = 99999
    with pytest.raises(ValueError, match="implausible"):
        validate(bad)
    with pytest.raises(ValueError, match="duplicate"):
        validate(pd.concat([good, good.iloc[[0]]]))


def test_parse_sahkotin_is_already_eur_mwh_excl_vat():
    from elec.ingest.prices import parse_sahkotin

    df = parse_sahkotin({"prices": [
        {"date": "2026-12-10T00:15:00.000Z", "value": 34.11},
        {"date": "2026-12-10T00:00:00.000Z", "value": 38.98},
    ]})
    assert list(df["price_eur_mwh"]) == [38.98, 34.11]          # sorted, unchanged
    assert (df["source"] == "sahkotin").all()
    assert parse_sahkotin({"prices": []}).empty
    with pytest.raises(ValueError, match="no 'prices'"):
        parse_sahkotin({"data": []})
