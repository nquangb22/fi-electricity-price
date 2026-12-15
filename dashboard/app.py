"""Streamlit dashboard. Run: streamlit run dashboard/app.py"""

from __future__ import annotations

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from elec.analysis.cheapest import cheapest_window, monthly_savings, to_consumer_c_kwh
from elec.db import queries
from elec.db.conn import get_engine

TZ = "Europe/Helsinki"
MODEL = "hgb_v1"
COLORS = {"price": "#2563eb", "forecast": "#d97706", "naive": "#94a3b8", "window": "#16a34a"}

st.set_page_config(page_title="FI electricity prices", page_icon="⚡", layout="wide")


# ---------- data ----------

@st.cache_resource
def engine():
    return get_engine()


@st.cache_data(ttl=900)
def load_prices(start: pd.Timestamp, end: pd.Timestamp) -> pd.Series:
    return queries.load_prices(start, end, engine=engine())


@st.cache_data(ttl=900)
def load_forecasts(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    return queries.load_forecasts(start, end, engine=engine())


@st.cache_data(ttl=900)
def last_updated() -> dict:
    return queries.last_updated(engine=engine())


now = pd.Timestamp.now(tz=TZ)
today = now.normalize().tz_localize(None)
tomorrow = today + pd.Timedelta(days=1)
day_after = today + pd.Timedelta(days=2)


def bounds(day):
    return queries.helsinki_day_bounds(day)


try:
    meta = last_updated()
except Exception as e:  # noqa: BLE001 — DB down or not configured: show it, don't crash
    st.error(f"Can't reach the database: {e}")
    st.stop()

if meta["last_slot"] is None:
    st.info("No data yet — run `python -m elec.pipeline --backfill 2025-01-01` first.")
    st.stop()

prices = load_prices(bounds(today - pd.Timedelta(days=45))[0], bounds(day_after)[1])
p_today = prices[(prices.index >= bounds(today)[0]) & (prices.index < bounds(today)[1])]
p_tom = prices[(prices.index >= bounds(tomorrow)[0]) & (prices.index < bounds(tomorrow)[1])]
tomorrow_out = len(p_tom) >= 92
forecast_day = day_after if tomorrow_out else tomorrow
fc_all = load_forecasts(bounds(today - pd.Timedelta(days=15))[0], bounds(day_after)[1])


# ---------- header + controls ----------

st.title("⚡ Finnish electricity spot prices")
fetched = meta["fetched"].tz_convert(TZ) if meta["fetched"] is not None else None
st.caption(
    f"Data last updated **{fetched:%a %d %b %H:%M}** (Helsinki) · day-ahead prices, Finland · "
    "15-min slots" if fetched else "")

c1, c2 = st.columns([1, 1])
unit = c1.radio("Unit", ["c/kWh incl. VAT", "EUR/MWh excl. VAT"], horizontal=True,
                help="c/kWh incl. 25.5 % VAT is what households see — energy part only, "
                     "without retailer margin, transfer fee or electricity tax.")
hours = c2.slider("Cheapest window length (h)", 1, 6, 3)
consumer = unit.startswith("c/kWh")
u = "c/kWh" if consumer else "€/MWh"


def conv(x):
    return to_consumer_c_kwh(x) if consumer else x


def fmt(x):
    return f"{conv(x):.2f} {u}" if consumer else f"{conv(x):.1f} {u}"


# ---------- KPIs ----------

k = st.columns(4)
cur = p_today[p_today.index <= now.tz_convert("UTC")]
k[0].metric("Now", fmt(cur.iloc[-1]) if not cur.empty else "–")
k[1].metric("Today avg", fmt(p_today.mean()) if not p_today.empty else "–")
if tomorrow_out:
    k[2].metric("Tomorrow avg", fmt(p_tom.mean()),
                f"{conv(p_tom.mean()) - conv(p_today.mean()):+.2f} vs today",
                delta_color="inverse")
    w = cheapest_window(p_tom, hours)
    k[3].metric(f"Cheapest {hours} h tomorrow",
                f"{w['start'].tz_convert(TZ):%H:%M}–{w['end'].tz_convert(TZ):%H:%M}",
                f"avg {fmt(w['avg_price'])}", delta_color="off", delta_arrow="off")
else:
    k[2].metric("Tomorrow avg", "not out yet")
    rem = p_today[p_today.index >= now.tz_convert("UTC").floor("15min")]
    if len(rem) >= hours * 4:
        w = cheapest_window(rem, hours)
        k[3].metric(f"Cheapest {hours} h left today",
                    f"{w['start'].tz_convert(TZ):%H:%M}–{w['end'].tz_convert(TZ):%H:%M}",
                    f"avg {fmt(w['avg_price'])}", delta_color="off", delta_arrow="off")


# ---------- today + tomorrow chart ----------

def forecast_wide(day) -> pd.DataFrame:
    s, e = bounds(day)
    f = fc_all[(fc_all["target_ts_utc"] >= s) & (fc_all["target_ts_utc"] < e)]
    if f.empty:
        return pd.DataFrame()
    return f.pivot_table(index="target_ts_utc", columns="model", values="price_eur_mwh")


def add_band(fig, wide, name):
    if f"{MODEL}_p10" not in wide:
        return
    x = wide.index.tz_convert(TZ)
    fig.add_trace(go.Scatter(x=x, y=conv(wide[f"{MODEL}_p90"]), line={"width": 0},
                             line_shape="hv", showlegend=False, hoverinfo="skip"))
    fig.add_trace(go.Scatter(x=x, y=conv(wide[f"{MODEL}_p10"]), line={"width": 0},
                             line_shape="hv", fill="tonexty", name=f"{name} P10–P90",
                             fillcolor="rgba(217,119,6,0.15)", hoverinfo="skip"))


st.subheader("Today and tomorrow")
if not tomorrow_out:
    st.info("Tomorrow's prices aren't published yet — they come out around **14:00** Finnish "
            "time. Showing the model forecast for tomorrow instead (dashed).")

fig = go.Figure()
shown = pd.concat([p_today, p_tom])
fig.add_trace(go.Scatter(x=shown.index.tz_convert(TZ), y=conv(shown), name="Spot price",
                         line={"color": COLORS["price"], "width": 2}, line_shape="hv",
                         hovertemplate="%{x|%a %H:%M}<br>%{y:.2f} " + u + "<extra></extra>"))
if not tomorrow_out:
    fw = forecast_wide(tomorrow)
    if not fw.empty:
        add_band(fig, fw, "Forecast")
        fig.add_trace(go.Scatter(x=fw.index.tz_convert(TZ), y=conv(fw[MODEL]),
                                 name="Forecast", line={"color": COLORS["forecast"], "dash": "dash"},
                                 line_shape="hv"))
for day_prices in (p_today, p_tom):
    if len(day_prices) >= hours * 4:
        w = cheapest_window(day_prices, hours)
        fig.add_vrect(x0=w["start"].tz_convert(TZ), x1=w["end"].tz_convert(TZ),
                      fillcolor=COLORS["window"], opacity=0.15, line_width=0,
                      annotation_text=f"cheapest {hours} h", annotation_position="top left")
fig.add_vline(x=now.to_pydatetime(), line_dash="dot", line_color="#64748b")
fig.update_layout(height=380, margin={"l": 10, "r": 10, "t": 30, "b": 10}, hovermode="x unified",
                  yaxis_title=u, legend={"orientation": "h", "y": 1.12})
st.plotly_chart(fig, width="stretch")


# ---------- forecast for the next unpublished day ----------

if tomorrow_out:
    st.subheader(f"Forecast for {forecast_day:%A %d %b}")
    fw = forecast_wide(forecast_day)
    if fw.empty:
        st.info("No forecast for this day yet — it's made by the daily run after prices "
                "are published (`python -m elec.pipeline`).")
    else:
        issued = fc_all.loc[(fc_all["model"] == MODEL)
                            & (fc_all["target_ts_utc"] >= bounds(forecast_day)[0]),
                            "issued_at"].max()
        fig = go.Figure()
        add_band(fig, fw, "Forecast")
        fig.add_trace(go.Scatter(x=fw.index.tz_convert(TZ), y=conv(fw[MODEL]), name="Forecast",
                                 line={"color": COLORS["forecast"], "width": 2}, line_shape="hv"))
        wf = cheapest_window(fw[MODEL], hours)
        fig.add_vrect(x0=wf["start"].tz_convert(TZ), x1=wf["end"].tz_convert(TZ),
                      fillcolor=COLORS["window"], opacity=0.15, line_width=0,
                      annotation_text=f"likely cheapest {hours} h",
                      annotation_position="top left")
        fig.update_layout(height=300, margin={"l": 10, "r": 10, "t": 30, "b": 10},
                          hovermode="x unified", yaxis_title=u,
                          legend={"orientation": "h", "y": 1.15})
        st.plotly_chart(fig, width="stretch")
        st.caption(f"Issued {issued.tz_convert(TZ):%a %d %b %H:%M}. Forecast avg "
                   f"{fmt(fw[MODEL].mean())}; likely cheapest {hours} h: "
                   f"{wf['start'].tz_convert(TZ):%H:%M}–{wf['end'].tz_convert(TZ):%H:%M}. "
                   "Shaded band = P10–P90 (too narrow in practice — see accuracy below).")


# ---------- forecast vs actual ----------

st.subheader("How good is the forecast? Last 14 days")
s14, e14 = bounds(today - pd.Timedelta(days=14))[0], bounds(today)[1]
hist = fc_all[(fc_all["target_ts_utc"] >= s14) & (fc_all["target_ts_utc"] < e14)]
if hist.empty:
    st.info("No past forecasts yet — run `python -m elec.forecast.model backtest`.")
else:
    wide = hist.pivot_table(index="target_ts_utc", columns="model", values="price_eur_mwh")
    actual = prices.reindex(wide.index)
    fig = go.Figure()
    x = wide.index.tz_convert(TZ)
    fig.add_trace(go.Scatter(x=x, y=conv(actual), name="Actual",
                             line={"color": COLORS["price"], "width": 1.5}))
    fig.add_trace(go.Scatter(x=x, y=conv(wide[MODEL]), name="Model (hgb_v1)",
                             line={"color": COLORS["forecast"], "width": 1.5}))
    if "seasonal_naive" in wide:
        fig.add_trace(go.Scatter(x=x, y=conv(wide["seasonal_naive"]),
                                 name="Baseline: same slot last week",
                                 line={"color": COLORS["naive"], "width": 1, "dash": "dot"}))
    fig.update_layout(height=320, margin={"l": 10, "r": 10, "t": 30, "b": 10}, hovermode="x unified",
                      yaxis_title=u, legend={"orientation": "h", "y": 1.15})
    st.plotly_chart(fig, width="stretch")

    def mae(col):
        if col not in wide:
            return np.nan
        d = pd.concat([actual, wide[col]], axis=1).dropna()
        return float((d.iloc[:, 0] - d.iloc[:, 1]).abs().mean())

    m_model, m_week, m_day = mae(MODEL), mae("seasonal_naive"), mae("naive_1d")
    m = st.columns(3)
    m[0].metric("Model MAE", f"{m_model:.1f} €/MWh")
    m[1].metric("Baseline: last week", f"{m_week:.1f} €/MWh",
                f"model {1 - m_model / m_week:.0%} better" if m_week else None)
    if not np.isnan(m_day):
        m[2].metric("Baseline: yesterday", f"{m_day:.1f} €/MWh",
                    f"model {1 - m_model / m_day:.0%} better")
    st.caption("MAE = average size of the miss per 15-min slot, wholesale €/MWh. Forecasts are "
               "issued before the day's prices are published (walk-forward, no peeking).")


# ---------- savings calculator ----------

st.subheader("Is shifting worth it? Savings calculator")
c1, c2 = st.columns(2)
kwh = c1.slider("Flexible load per day (kWh)", 1, 40, 10,
                help="EV charging ≈ 10 kWh/day, sauna ≈ 6–8 kWh, laundry + dishwasher ≈ 2–3 kWh")
period = c2.select_slider("Based on the last", options=[7, 14, 30], value=30,
                          format_func=lambda d: f"{d} days")
hist_prices = prices[(prices.index >= bounds(today - pd.Timedelta(days=period))[0])
                     & (prices.index < bounds(today)[1])]
try:
    sv = monthly_savings(hist_prices, kwh, hours)
    k = st.columns(3)
    k[0].metric("Saving per month", f"{sv['eur_per_month']:.2f} €")
    k[1].metric("Per day", f"{sv['eur_per_day']:.2f} €")
    k[2].metric("Avg cheapest window vs day avg",
                f"{to_consumer_c_kwh(sv['avg_best_window_eur_mwh']):.2f} c/kWh",
                f"{to_consumer_c_kwh(sv['avg_best_window_eur_mwh'] - sv['avg_price_eur_mwh']):.2f}"
                " c/kWh", delta_color="inverse")
    d = sv["daily"]
    fig = go.Figure(go.Bar(x=pd.to_datetime(d["day"]), y=d["saving_eur"],
                           marker_color=COLORS["window"],
                           hovertemplate="%{x|%a %d %b}: %{y:.2f} €<extra></extra>"))
    fig.update_layout(height=220, margin={"l": 10, "r": 10, "t": 10, "b": 10}, yaxis_title="€ saved")
    st.plotly_chart(fig, width="stretch")
    st.caption(f"Running {kwh} kWh/day in each day's cheapest {hours} h window instead of at the "
               "day-average price. Includes VAT; transfer fees and electricity tax are per kWh, "
               "so they don't change when you shift load.")
except ValueError as e:
    st.info(f"Not enough data for the calculator: {e}")

st.divider()
st.caption("Sources: day-ahead prices ENTSO-E Transparency Platform (fallback sahkotin.fi / "
           "porssisahko.net), weather FMI open data, grid data Fingrid. Wholesale prices exclude "
           "retailer margin, transfer and tax. Code: fi-electricity-price.")
