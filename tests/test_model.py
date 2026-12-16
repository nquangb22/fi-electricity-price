import numpy as np
import pandas as pd
import pytest

from elec.forecast import model


def _prices(days=40, start="2026-10-01"):
    idx = pd.date_range(pd.Timestamp(start).tz_localize("Europe/Helsinki"),
                        periods=days * 96, freq="15min").tz_convert("UTC")
    rng = np.random.default_rng(0)
    local_hour = idx.tz_convert("Europe/Helsinki").hour
    vals = 50 + 30 * np.sin(local_hour / 24 * 2 * np.pi) + rng.normal(0, 5, len(idx))
    return pd.Series(vals, index=idx)


def _weather(prices):
    idx = pd.date_range(prices.index[0], prices.index[-1], freq="1h")
    return pd.DataFrame({"helsinki_vantaa_temp_c": np.linspace(5, -10, len(idx))}, index=idx)


def test_target_index_handles_dst():
    assert len(model.target_index("2026-12-15")) == 96
    assert len(model.target_index("2026-03-29")) == 92     # spring forward
    assert len(model.target_index("2026-10-25")) == 100    # fall back


def test_features_do_not_leak_target_day_or_post_issue_weather():
    prices, day = _prices(), pd.Timestamp("2026-11-01")
    weather = _weather(prices)
    idx = model.target_index(day)
    before = model.build_features(prices, idx, weather)

    tampered_p = prices.copy()
    tampered_p[tampered_p.index >= idx[0]] = 9999          # target day and later
    tampered_w = weather.copy()
    tampered_w[tampered_w.index >= model.issue_time(day)] = -99
    after = model.build_features(tampered_p, idx, tampered_w)

    pd.testing.assert_frame_equal(before, after)
    assert before["lag1d"].notna().all() and before["lag7d"].notna().all()
    assert before.filter(like="w_").notna().all().all()


def _weather_fc(prices):
    """Every value encodes its own lead and valid time, so a mix-up shows."""
    idx = pd.date_range(prices.index[0].floor("1h"), prices.index[-1], freq="1h")
    hours = np.arange(len(idx), dtype=float)
    return pd.DataFrame({(lead, metric, "vaasa"): 100 * lead + hours % 10
                         for lead in (2, 3) for metric in ("wind_ms", "temp_c")}, index=idx)


@pytest.mark.parametrize("hours_before", [15, 18, 35.5])
def test_weather_forecast_lead_existed_at_issue_time(hours_before):
    offset = pd.Timedelta(hours=hours_before)
    lead = model.weather_lead(offset)
    for day in ("2026-12-15", "2026-07-15", "2026-10-25", "2026-03-29"):
        made = model.target_index(day)[-1] - pd.Timedelta(days=lead)      # newest one used
        assert made + model.WEATHER_DELAY <= model.issue_time(day, offset)


def test_weather_lead_refuses_forecasts_from_the_future():
    assert model.weather_lead(pd.Timedelta(hours=15)) == 2
    assert model.weather_lead(pd.Timedelta(hours=35.5)) == 3       # 2-day-old ones don't exist yet
    with pytest.raises(ValueError, match="old enough"):
        model.weather_lead(pd.Timedelta(hours=80))


def test_weather_features_ignore_other_leads_and_later_days():
    prices = _prices()
    fc, idx = _weather_fc(prices), model.target_index("2026-11-01")
    before = model.build_features(prices, idx, weather_fc=fc)
    tampered = fc.copy()
    tampered[3] = -999.0                                    # a lead this issue time doesn't use
    tampered.loc[tampered.index >= idx[-1] + pd.Timedelta(hours=1)] = -999.0
    after = model.build_features(prices, idx, weather_fc=tampered)
    cols = [c for c in before if c.startswith("fc_")]
    assert len(cols) == 9 and before[cols].notna().all().all()
    pd.testing.assert_frame_equal(before[cols], after[cols])
    assert before["fc_temp"].iloc[0] == fc[(2, "temp_c", "vaasa")][idx[0]]


def test_lag_features_point_at_right_slots():
    prices = _prices()
    idx = model.target_index("2026-10-20")                 # no DST change in the week before
    f = model.build_features(prices, idx, None)
    assert f["lag1d"].iloc[0] == pytest.approx(prices[idx[0] - pd.Timedelta(days=1)])
    assert f["lag7d"].iloc[10] == pytest.approx(prices[idx[10] - pd.Timedelta(days=7)])


def test_lags_follow_helsinki_wall_clock_across_dst():
    # 1 Nov is one week after the 25 Oct fall-back: same *local* slot ≠ 168 h earlier in UTC
    prices = _prices()
    idx = model.target_index("2026-11-01")
    f = model.build_features(prices, idx, None)
    local_week_ago = (idx[10].tz_convert("Europe/Helsinki").tz_localize(None)
                      - pd.Timedelta(days=7)).tz_localize("Europe/Helsinki").tz_convert("UTC")
    assert f["lag7d"].iloc[10] == pytest.approx(prices[local_week_ago])


def test_backtest_is_walk_forward_and_beats_noise():
    prices = _prices(days=40)
    bt = model.backtest(prices, test_days=4, retrain_every=2)
    assert bt["day"].nunique() == 4
    assert (bt["issued_at"] < bt.index).all()                # issued before the slot
    m = model.metrics(bt)
    assert {model.MODEL, "seasonal_naive", "naive_1d"} <= set(m.index)
    assert m.loc[model.MODEL, "MAE"] < 15                       # noise sd is 5
    rows = model.to_rows(bt, None)
    assert set(rows["model"]) >= {model.MODEL, f"{model.MODEL}_p10", f"{model.MODEL}_p90", "seasonal_naive"}


def test_band_margins_bring_coverage_to_80_percent():
    rng = np.random.default_rng(1)
    point = pd.Series(rng.uniform(0, 200, 20_000))
    actual = point + rng.normal(0, 0.3, len(point)) * (point + 20)
    narrow = pd.DataFrame({"point": point, "p10": point - 5, "p90": point + 5})
    m = model.band_margins(narrow, actual)
    scale = model._band_scale(point)
    inside = actual.between(narrow["p10"] - m["p10"] * scale, narrow["p90"] + m["p90"] * scale)
    assert inside.mean() == pytest.approx(0.8, abs=0.01)
    wide = pd.DataFrame({"point": point, "p10": point - 900, "p90": point + 900})
    assert max(model.band_margins(wide, actual).values()) < 0     # too wide gets narrower


def test_calibration_uses_only_held_out_days_and_keeps_the_point_forecast(monkeypatch):
    monkeypatch.setattr(model, "CALIBRATION_DAYS", 7)
    monkeypatch.setattr(model, "MIN_FIT_DAYS", 10)
    prices = _prices(days=30)
    X, y = model._training_set(prices, None, None, None, "2026-10-28")
    fitted_until = []
    real_fit = model.fit
    monkeypatch.setattr(model, "fit", lambda X, y: fitted_until.append(X.index[-1]) or real_fit(X, y))
    cal = model.fit_calibrated(X, y)
    assert fitted_until[0] - fitted_until[1] == pd.Timedelta(days=7, hours=1)   # 25 Oct has 25 h
    plain = {k: v for k, v in cal.items() if k != "margins"}
    a, b = model.predict(cal, X), model.predict(plain, X)
    pd.testing.assert_series_equal(a["point"], b["point"])
    assert (a["p10"] <= a["point"]).all() and (a["point"] <= a["p90"]).all()


def test_short_history_skips_calibration():
    X, y = model._training_set(_prices(days=30), None, None, None, "2026-10-28")
    assert "margins" not in model.fit_calibrated(X, y)
