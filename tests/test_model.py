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
    assert {"hgb_v1", "seasonal_naive", "naive_1d"} <= set(m.index)
    assert m.loc["hgb_v1", "MAE"] < 15                       # noise sd is 5
    rows = model.to_rows(bt, None)
    assert set(rows["model"]) >= {"hgb_v1", "hgb_v1_p10", "hgb_v1_p90", "seasonal_naive"}
