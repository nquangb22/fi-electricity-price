"""Streamlit dashboard for households: is power cheap now, and when should I use it?

Run: streamlit run dashboard/app.py
"""

from __future__ import annotations

import html

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st

from elec.analysis.cheapest import cheapest_window, monthly_savings, to_consumer_c_kwh
from elec.analysis.market import best_time, hourly_mean, price_level
from elec.db import queries
from elec.db.conn import get_engine

TZ = "Europe/Helsinki"
MODEL = queries.FORECAST_MODEL

# name, kWh per run, hours, allowed local hours (nobody heats the sauna at 3 am)
CHORES = [
    ("Car charging", 10.0, 3, (0, 24)),
    ("Sauna", 7.0, 1.5, (16, 23)),
    ("Laundry", 1.0, 2, (7, 22)),
    ("Dishwasher", 1.0, 2, (0, 24)),
]

st.set_page_config(page_title="Finnish electricity price", page_icon=":material/bolt:",
                   layout="wide")

# ---------- look ----------
# The band at the top is navy in both themes, so its colours are fixed. Below it, text inherits
# the active theme and CSS uses light-dark(), which follows the theme the browser really shows.
# DARK only picks chart fills, where a wrong guess still stays readable.
DARK = (st.context.theme.type or "light") == "dark"
NAVY, BAND_TEXT, BAND_MUTED = "#13213c", "#f3f6fb", "#a3b3cc"
MUTED = "#7f8da3"                          # readable on white and on near-black
GRID = "rgba(127,141,163,0.22)"
FONT = "'Hanken Grotesk', system-ui, sans-serif"
# Mint–slate–coral: checked for colour-blind separation on navy, white and near-black. The
# average line and the wording carry the same information without colour.
BAND_LEVEL = {"cheap": "#23b390", "normal": "#62779b", "pricey": "#ea7145"}
PAGE_LEVEL = BAND_LEVEL if DARK else {"cheap": "#0f9f86", "normal": "#aab7c8", "pricey": "#e8683a"}
WORD = {"cheap": "cheap", "normal": "near average", "pricey": "expensive"}


def rgba(hex_: str, a: float) -> str:
    h = hex_.lstrip("#")
    return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{a})"


st.markdown("""
<style>
[data-testid="stHeader"] { background: transparent; }
[data-testid="stAppViewContainer"] { overflow-x: clip; }
.block-container { max-width: 1160px; padding: 0 1.25rem 4rem; }
.block-container h2 { font-size: 1.5rem; font-weight: 700; letter-spacing: -.01em; padding: 0 0 .2rem; }

/* full-width navy band */
.st-key-band { background: #13213c; color: #f3f6fb; padding: 1.5rem 0 1.75rem; margin-bottom: 2rem;
  box-shadow: 0 0 0 100vmax #13213c; clip-path: inset(-3rem -100vmax 0); }
.st-key-band p { margin: 0; }
.st-key-band [data-testid="stWidgetLabel"] p { color: #a3b3cc; }
.st-key-band button[role="radio"] { background: transparent; color: #a3b3cc;
  border-color: rgba(255,255,255,.22); }
.st-key-band button[role="radio"]:hover { color: #fff; background: rgba(255,255,255,.08); }
.st-key-band button[role="radio"][aria-checked="true"] { background: #f3f6fb; color: #13213c;
  border-color: #f3f6fb; }
.brand { font-weight: 700; font-size: 1.05rem; }
.brand span { color: #a3b3cc; font-weight: 400; margin-left: .6rem; font-size: .9rem; }
.band-h { font-size: clamp(2rem, 4.6vw, 3.1rem); font-weight: 700; line-height: 1.06;
  letter-spacing: -.02em; max-width: 20ch; margin: 1.2rem 0 1.6rem; text-wrap: balance; }
.facts { margin-bottom: 1.6rem; display: grid; grid-template-columns: 1.1fr 1.5fr 1fr 1fr; border-top: 1px solid rgba(255,255,255,.18); }
.facts > div { padding: 1rem 1.25rem .4rem; border-left: 1px solid rgba(255,255,255,.18); min-width: 0; }
.facts > div:first-child { padding-left: 0; border-left: 0; }
.facts .k, .facts .n { color: #a3b3cc; font-size: .9rem; }
.facts .v { font-size: 1.9rem; font-weight: 650; line-height: 1.25; letter-spacing: -.01em; }
.facts .v small { font-size: .95rem; font-weight: 400; color: #a3b3cc; letter-spacing: 0; margin-left: .25rem; }
.sub-h { font-weight: 650; font-size: 1.1rem; }
.keys { display: flex; flex-wrap: wrap; gap: .35rem 1.3rem; font-size: .88rem; color: #a3b3cc; }
.dot { display: inline-block; width: .68em; height: .68em; border-radius: 2px; margin-right: .45em; }

/* schedule */
.plan { width: 100%; margin-bottom: .9rem; }
.plan .row { display: grid; grid-template-columns: 9.5rem minmax(0,1fr) 11.5rem; gap: 0 1.5rem;
  align-items: center; padding: .95rem 0; border-top: 1px solid light-dark(#dbe2eb, #26344f); }
.plan .row:last-child { border-bottom: 1px solid light-dark(#dbe2eb, #26344f); }
.plan b { font-weight: 650; font-size: 1.05rem; }
.plan small { display: block; font-size: .87rem; color: light-dark(#5a6a82, #9fb0c9); }
.plan .when { text-align: right; font-variant-numeric: tabular-nums; }
.plan .rail { position: relative; height: 12px; border-radius: 3px; background: light-dark(#e9eef4, #1b2945); }
.plan .rail i { position: absolute; top: 0; height: 100%; border-radius: 3px; min-width: 4px;
  background: light-dark(#0f9f86, #23b390); }
.plan .rail u { position: absolute; top: -4px; height: 20px; width: 1px; background: light-dark(#a9b6c7, #4b5d7e); }
.plan .scale { padding: 0 0 .35rem; border: 0; }
.plan .scale div { position: relative; height: 1.2rem; }
.plan .scale div span { position: absolute; font-size: .82rem; white-space: nowrap; color: light-dark(#5a6a82, #9fb0c9); }
.save { margin: .6rem 0 .9rem; font-size: 3.4rem; font-weight: 700; line-height: 1; letter-spacing: -.03em; }
.save small { font-size: 1.05rem; font-weight: 400; letter-spacing: 0; margin-left: .4rem;
  color: light-dark(#5a6a82, #9fb0c9); }

@media (max-width: 700px) {
  .brand span { display: block; margin: 0; }
  .facts { grid-template-columns: 1fr 1fr; }
  .facts > div { padding: .8rem 0 .7rem; border-left: 0; }
  .facts > div:nth-child(-n+2) { grid-column: 1 / -1; border-bottom: 1px solid rgba(255,255,255,.18); }
  .plan .row { grid-template-columns: 1fr auto; gap: .7rem 1rem; }
  .plan .rail, .plan .scale div { grid-column: 1 / -1; order: 3; }
  .plan .scale > span { display: none; }
  .plan .scale div { order: 0; }
}
</style>""", unsafe_allow_html=True)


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


def bounds(day):
    return queries.helsinki_day_bounds(day)


now = pd.Timestamp.now(tz=TZ)
today = now.normalize().tz_localize(None)
tomorrow = today + pd.Timedelta(days=1)
day_after = today + pd.Timedelta(days=2)

try:
    meta = last_updated()
except Exception as e:  # noqa: BLE001 — DB down or not configured: show it, don't crash
    st.error(f"Can't reach the database: {e}")
    st.stop()
if meta["last_slot"] is None:
    st.info("No data yet — run `python -m elec.pipeline --backfill 2025-01-01` first.")
    st.stop()

prices = load_prices(bounds(today - pd.Timedelta(days=31))[0], bounds(tomorrow)[1])
fc_all = load_forecasts(bounds(today - pd.Timedelta(days=15))[0], bounds(day_after)[1])


def day_slice(s: pd.Series, day) -> pd.Series:
    a, b = bounds(day)
    return s[(s.index >= a) & (s.index < b)]


p_today, p_tom = day_slice(prices, today), day_slice(prices, tomorrow)
if p_today.empty:
    st.warning(f"Today's prices are missing. The newest price is from "
               f"{meta['last_slot'].tz_convert(TZ):%a %d %b %H:%M}, so the daily update "
               "has probably failed.")
    st.stop()
tomorrow_out = len(p_tom) >= 92
forecast_day = day_after if tomorrow_out else tomorrow


def forecast_wide(day) -> pd.DataFrame:
    a, b = bounds(day)
    f = fc_all[(fc_all["target_ts_utc"] >= a) & (fc_all["target_ts_utc"] < b)]
    if f.empty:
        return pd.DataFrame()
    return f.pivot_table(index="target_ts_utc", columns="model", values="price_eur_mwh")


fw = forecast_wide(forecast_day)
has_forecast = MODEL in fw


# ---------- formatting ----------

def day_word(ts: pd.Timestamp) -> str:
    d = ts.tz_convert(TZ).normalize().tz_localize(None)
    return {today: "today", tomorrow: "tomorrow"}.get(d, f"{d:%A}")


def span(w: dict) -> str:
    # word joiners (U+2060) keep the range on one line
    return f"{w['start'].tz_convert(TZ):%H:%M}\u2060–\u2060{w['end'].tz_convert(TZ):%H:%M}"


CONFIG = {"displayModeBar": False, "scrollZoom": False}


def style(fig: go.Figure, height: int, legend: bool = False, muted: str = MUTED,
          grid: str = GRID) -> go.Figure:
    fig.update_layout(
        height=height, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font={"family": FONT, "size": 13},
        margin={"l": 4, "r": 4, "t": 30, "b": 4}, showlegend=legend, dragmode=False,
        legend={"orientation": "h", "x": 0, "y": 1.0, "yanchor": "bottom",
                "bgcolor": "rgba(0,0,0,0)"},
        hoverlabel={"font": {"family": FONT, "size": 14}},
    )
    fig.update_xaxes(showgrid=False, zeroline=False, tickfont={"color": muted}, fixedrange=True)
    fig.update_yaxes(gridcolor=grid, zeroline=False, tickfont={"color": muted}, nticks=5,
                     ticksuffix=" ", fixedrange=True)
    return fig


# ---------- what we know right now ----------

slot = now.tz_convert("UTC").floor("15min")
upcoming = prices[prices.index >= slot]
cur = float(upcoming.iloc[0]) if not upcoming.empty else float(p_today.iloc[-1])
avg_today = float(p_today.mean())

hour0 = now.floor("1h")
actual = hourly_mean(prices[prices.index >= hour0.tz_convert("UTC")])
guess = hourly_mean(fw[MODEL]) if has_forecast and not tomorrow_out else pd.Series(dtype=float)
# The market day follows Central European Time, so tomorrow's first Helsinki hour is published
# a day early: real prices win wherever both exist.
guess = guess[~guess.index.isin(actual.index)]
bars = actual.to_frame("v").assign(forecast=False)
if len(guess):
    bars = pd.concat([bars, guess.to_frame("v").assign(forecast=True)])
bars["level"] = [price_level(v, avg_today) for v in bars["v"]]

# The headline uses whole hours, like the bars: one odd 15-min slot must not contradict the chart.
level = bars["level"].iloc[0] if len(actual) else price_level(cur, avg_today)
# "cheap until 08:00": the first later hour with another level, among published prices only
change = next((t for t in actual.index[1:] if bars.loc[t, "level"] != level), None)
headline = f"Electricity is {WORD[level]} " + (
    f"until {change:%H:%M}{' tomorrow' if day_word(change) == 'tomorrow' else ''}"
    if change is not None else "right now")


# ---------- navy band: headline, key figures, hourly chart ----------

with st.container(key="band"):
    with st.container(horizontal=True, horizontal_alignment="distribute",
                      vertical_alignment="center"):
        fetched = meta["fetched"]
        st.markdown('<div class="brand">Finnish electricity price'
                    + (f"<span>Updated {fetched.tz_convert(TZ):%a %d %b, %H:%M}</span>"
                       if fetched is not None else "") + "</div>",
                    unsafe_allow_html=True, width="content")
        unit = st.segmented_control(
            "Unit", ["c/kWh", "€/MWh"], default="c/kWh", label_visibility="collapsed",
            width="content") or "c/kWh"
    band_top = st.container()
    with st.container(horizontal=True, horizontal_alignment="distribute",
                      vertical_alignment="center"):
        st.markdown('<div class="sub-h">Price by hour</div>', unsafe_allow_html=True,
                    width="content")
        hours = st.segmented_control(
            "Cheapest window", [1, 2, 3, 4, 5, 6], default=3, format_func=lambda h: f"{h} h",
            label_visibility="collapsed", width="content") or 3
    band_chart = st.container()

consumer = unit == "c/kWh"


def conv(x):
    return to_consumer_c_kwh(x) if consumer else x


def num(x) -> str:
    return f"{conv(x):.1f}"


def versus(x: float, ref: float, ref_name: str) -> str:
    """'34 % below average'. A percentage only makes sense against a clearly positive reference."""
    if ref <= 5:
        return ""
    d = x / ref - 1
    return f"Same as {ref_name}" if abs(d) < 0.01 else \
        f"{abs(d):.0%} {'below' if d < 0 else 'above'} {ref_name}"


best = best_time(upcoming, hours)
maybe = cheapest_window(fw[MODEL], hours) if has_forecast and not tomorrow_out else None


def fact(k: str, v: str, small: str, note: str) -> str:
    return (f'<div><div class="k">{k}</div><div class="v">{v}<small>{small}</small></div>'
            f'<div class="n">{note}</div></div>')


# before tomorrow's prices are out we only know the rest of today, so don't claim more than that
if best is None:
    cheapest = fact(f"Cheapest {hours} h", "–", "", "Known when tomorrow's prices are out")
else:
    note = f"{num(best['avg_price'])} {unit} on average"
    if maybe and maybe["avg_price"] < best["avg_price"]:
        note = f"Forecast: {num(maybe['avg_price'])} tomorrow {span(maybe)}"
    cheapest = fact(f"Cheapest {hours} h{'' if tomorrow_out else ' of published prices'}",
                    span(best), day_word(best["start"]), note)
if tomorrow_out:
    tom = fact("Tomorrow's average", num(p_tom.mean()), "",
               versus(float(p_tom.mean()), avg_today, "today"))
elif has_forecast:
    tom = fact("Tomorrow, forecast", num(fw[MODEL].mean()), "",
               versus(float(fw[MODEL].mean()), avg_today, "today"))
else:
    tom = fact("Tomorrow's average", "–", "", "Published around 14:00")

band_top.markdown(
    f'<div class="band-h">{headline}</div><div class="facts">'
    + fact("Price now", num(cur), unit, versus(cur, avg_today, "today's average"))
    + cheapest
    + fact("Today's average", num(avg_today), "",
           f"{num(p_today.min())} to {num(p_today.max())}")
    + tom + "</div>", unsafe_allow_html=True)


def pos(ts: pd.Timestamp) -> float:
    """Hours since the first bar. Elapsed time, so DST days need no special case."""
    return (ts - hour0) / pd.Timedelta(hours=1)


with band_chart:
    x = np.array([pos(t) for t in bars.index]) + 0.5
    n_hours = float(x[-1] + 0.5)
    label = [f"{day_word(t).capitalize()} {t:%H}:00–{t + pd.Timedelta(hours=1):%H}:00"
             f"{', forecast' if f else ''}"
             for t, f in zip(bars.index, bars["forecast"], strict=True)]
    fig = go.Figure(go.Bar(
        x=x, y=conv(bars["v"]), width=0.78, customdata=label,
        marker={"color": [rgba(BAND_LEVEL[lv], 0.5 if f else 1.0)
                          for lv, f in zip(bars["level"], bars["forecast"], strict=True)],
                "cornerradius": 3, "line": {"width": 0}},
        hovertemplate="%{customdata}<br><b>%{y:.1f} " + unit + "</b><extra></extra>"))
    if best:
        a, b = pos(best["start"]), min(pos(best["end"]), n_hours)
        fig.add_vrect(x0=a, x1=b, fillcolor="#ffffff", opacity=0.1, line_width=0, layer="below")
        mid = (a + b) / 2 / n_hours      # keep the label inside the plot near either edge
        at, anchor = (a, "left") if mid < 0.12 else (b, "right") if mid > 0.88 \
            else ((a + b) / 2, "center")
        fig.add_annotation(x=at, xanchor=anchor, y=1, yref="paper", yanchor="bottom",
                           text=f"Cheapest {hours} h", showarrow=False,
                           font={"color": BAND_TEXT, "size": 13})
    fig.add_hline(y=conv(avg_today), line_width=1.5, line_dash="6px,4px", line_color=BAND_MUTED,
                  layer="below")
    ticks = [t for t in bars.index if t.hour % 6 == 0]
    midnight = next((t for t in bars.index[1:] if t.hour == 0), None)
    if midnight is not None:
        fig.add_vline(x=pos(midnight), line_width=1, line_color="rgba(255,255,255,0.28)")
    style(fig, 330, muted=BAND_MUTED, grid="rgba(255,255,255,0.09)")
    # theme=None switches off Streamlit's automatic margins, so leave room for the axis labels
    fig.update_layout(margin={"l": 34, "r": 4, "t": 30, "b": 48},
                      hoverlabel={"bgcolor": BAND_TEXT, "bordercolor": BAND_TEXT,
                                  "font": {"color": NAVY}})
    fig.update_xaxes(range=[0, n_hours], tickvals=[pos(t) for t in ticks],
                     ticktext=[f"{t:%H}:00" + (f"<br><b>{t:%a %d %b}</b>" if t.hour == 0 else "")
                               for t in ticks])
    st.plotly_chart(fig, width="stretch", theme=None, config=CONFIG)

    def key(color: str, text: str) -> str:
        return f'<span><span class="dot" style="background:{color}"></span>{text}</span>'

    keys = [key(BAND_LEVEL["cheap"], "Cheap"), key(BAND_LEVEL["normal"], "Average"),
            key(BAND_LEVEL["pricey"], "Expensive"),
            f"<span>Dashed line: today's average, {num(avg_today)} {unit}</span>"]
    if bars["forecast"].any():
        keys.append("<span>Faded bars: forecast</span>")
    if not tomorrow_out:
        keys.append("<span>Tomorrow's prices are published around 14:00</span>" if now.hour < 15
                    else "<span>Tomorrow's prices haven't arrived yet</span>")
    st.markdown(f'<div class="keys">{"".join(keys)}</div>', unsafe_allow_html=True)


# ---------- schedule + savings ----------

plan_col, save_col = st.columns([1.9, 1], gap="large")

with plan_col:
    st.header("When to use power", anchor=False)
    known = float((upcoming.index[-1] - slot) / pd.Timedelta(hours=1) + 0.25) \
        if not upcoming.empty else 1.0

    def left(ts: pd.Timestamp) -> float:
        return (ts - slot) / pd.Timedelta(hours=1) / known * 100

    marks = [t for t in upcoming.index.tz_convert(TZ)
             if t.minute == 0 and t.hour in (0, 12) and 17 < left(t) < 92]
    scale = '<span style="left:0">Now</span>' + "".join(
        f'<span style="left:{left(t):.1f}%;transform:translateX(-50%)">{t:%H:%M}</span>'
        for t in marks)
    lines = "".join(f'<u style="left:{left(t):.1f}%"></u>' for t in upcoming.index.tz_convert(TZ)
                    if t.hour == 0 and t.minute == 0 and left(t) > 0)
    rows = [f'<div class="row scale"><span></span><div>{scale}</div><span></span></div>']
    for name, kwh, length, (lo, hi) in CHORES:
        w = best_time(upcoming, length, lo, hi)
        info = f"<div><b>{html.escape(name)}</b><small>{kwh:g} kWh over {length:g} h</small></div>"
        if w is None:
            rows.append(f'<div class="row">{info}<div class="rail">{lines}</div><div class="when">'
                        '<b>Tomorrow</b><small>time not known yet</small></div></div>')
            continue
        cost = kwh * to_consumer_c_kwh(w["avg_price"]) / 100
        saves = kwh * to_consumer_c_kwh(avg_today) / 100 - cost
        money = f"{cost:.2f} €" + (f", saves {saves:.2f} €" if saves >= 0.005 else "")
        tom_mark = " tomorrow" if day_word(w["start"]) == "tomorrow" else ""
        width = left(w["end"]) - left(w["start"])
        rows.append(
            f'<div class="row">{info}<div class="rail">{lines}'
            f'<i style="left:{left(w["start"]):.1f}%;width:{width:.1f}%"></i></div>'
            f'<div class="when"><b>{span(w)}</b><small>{money}{tom_mark and "," + tom_mark}</small>'
            "</div></div>")
    st.markdown(f'<div class="plan">{"".join(rows)}</div>', unsafe_allow_html=True)
    st.caption(("" if tomorrow_out else "Based on the prices published so far. ")
               + "Savings compare with today's average price. Energy and VAT only: transfer fees "
                 "and electricity tax are the same at any hour.")

hist_prices = prices[(prices.index >= bounds(today - pd.Timedelta(days=30))[0])
                     & (prices.index < bounds(today)[1])]
with save_col:
    st.header("What you could save", anchor=False)
    amount = st.container()
    move = st.slider("Power you can move, kWh per day", 1, 40, 10)
    try:
        sv = monthly_savings(hist_prices, move, hours)
        amount.markdown(f'<div class="save">{sv["eur_per_month"]:.0f} €<small>a month</small></div>',
                        unsafe_allow_html=True)
        daily = sv["daily"]
        fig = go.Figure(go.Bar(
            x=pd.to_datetime(daily["day"]), y=daily["saving_eur"],
            marker={"color": PAGE_LEVEL["cheap"], "cornerradius": 2},
            hovertemplate="%{x|%a %d %b}<br><b>%{y:.2f} €</b><extra></extra>"))
        style(fig, 190)
        fig.update_layout(bargap=0.3, margin={"t": 10})
        fig.update_xaxes(tickformat="%d %b", nticks=4)
        fig.update_yaxes(ticksuffix=" € ", nticks=4)
        st.plotly_chart(fig, width="stretch", theme="streamlit", config=CONFIG)
        st.caption(f"Saved per day over the last 30 days, by using it in each day's cheapest "
                   f"{hours} hours instead of evenly over the day.")
    except ValueError as e:
        st.info(f"Not enough data for the calculator: {e}")


# ---------- background ----------

st.header("Behind the numbers", anchor=False)
tab_day, tab_fc, tab_acc, tab_tbl = st.tabs(
    ["Typical day", f"Forecast for {forecast_day:%A}", "Forecast accuracy", "Price table"])

with tab_day:
    typical = hourly_mean(hist_prices)
    typical = typical.groupby(typical.index.hour).mean()
    mean = float(typical.mean())
    fig = go.Figure(go.Bar(
        x=typical.index + 0.5, y=conv(typical), width=0.78, customdata=typical.index,
        marker={"color": [PAGE_LEVEL[price_level(v, mean)] for v in typical], "cornerradius": 3},
        hovertemplate="%{customdata}:00<br><b>%{y:.1f} " + unit + "</b><extra></extra>"))
    fig.add_hline(y=conv(mean), line_width=1.5, line_dash="6px,4px", line_color=MUTED,
                  layer="below")
    style(fig, 280)
    fig.update_xaxes(range=[0, 24], tickvals=[0, 6, 12, 18],
                     ticktext=["00:00", "06:00", "12:00", "18:00"])
    st.plotly_chart(fig, width="stretch", theme="streamlit", config=CONFIG)
    st.caption(f"Average price for each hour of the day over the last 30 days, in {unit}. Dashed "
               f"line: average of all hours, {num(mean)}.")

with tab_fc:
    if not has_forecast:
        st.info("No forecast yet. The daily update makes one after prices are published.")
    else:
        wf = cheapest_window(fw[MODEL], hours)
        issued = fc_all.loc[(fc_all["model"] == MODEL)
                            & (fc_all["target_ts_utc"] >= bounds(forecast_day)[0]),
                            "issued_at"].max()
        fx = fw.index.tz_convert(TZ)
        fig = go.Figure()
        if f"{MODEL}_p10" in fw and f"{MODEL}_p90" in fw:
            fig.add_trace(go.Scatter(x=fx, y=conv(fw[f"{MODEL}_p90"]), line={"width": 0},
                                     showlegend=False, hoverinfo="skip"))
            fig.add_trace(go.Scatter(x=fx, y=conv(fw[f"{MODEL}_p10"]), line={"width": 0},
                                     fill="tonexty", fillcolor=rgba(PAGE_LEVEL["cheap"], 0.15),
                                     name="Likely range", hoverinfo="skip"))
        fig.add_trace(go.Scatter(x=fx, y=conv(fw[MODEL]), name="Forecast",
                                 line={"color": PAGE_LEVEL["cheap"], "width": 2},
                                 hovertemplate="%{x|%H:%M}<br><b>%{y:.1f} " + unit
                                               + "</b><extra></extra>"))
        style(fig, 300, legend=True)
        fig.update_xaxes(tickformat="%H:%M")
        st.markdown(f"Around **{num(fw[MODEL].mean())} {unit}** on average, cheapest at "
                    f"**{span(wf)}**.")
        st.plotly_chart(fig, width="stretch", theme="streamlit", config=CONFIG)
        st.caption(f"Made {issued.tz_convert(TZ):%a %d %b, %H:%M}. Take the range loosely: in "
                   "testing, only 56% of real prices landed inside it.")

with tab_acc:
    s14, e14 = bounds(today - pd.Timedelta(days=14))[0], bounds(today)[1]
    hist = fc_all[(fc_all["target_ts_utc"] >= s14) & (fc_all["target_ts_utc"] < e14)]
    if hist.empty or MODEL not in set(hist["model"]):
        st.info("No past forecasts yet — run `python -m elec.forecast.model backtest`.")
    else:
        wide = hist.pivot_table(index="target_ts_utc", columns="model", values="price_eur_mwh")
        real = prices.reindex(wide.index)

        def mae(col: str) -> float:
            return float((real - wide[col]).abs().mean()) if col in wide else np.nan

        m_model = mae(MODEL)
        baselines = {"yesterday's price": mae("naive_1d"),
                     "last week's price": mae("seasonal_naive")}
        baselines = {k: v for k, v in baselines.items() if np.isfinite(v)}
        text = f"Off by **{num(m_model)} {unit}** on average over the last 14 days."
        if baselines:
            name, m_base = min(baselines.items(), key=lambda kv: kv[1])
            text += f" Simply repeating {name} would have been off by {num(m_base)}."
        st.markdown(text)
        hx = wide.index.tz_convert(TZ)
        fig = go.Figure()
        for series, name, color in ((real, "Real price", PAGE_LEVEL["cheap"]),
                                    (wide[MODEL], "Forecast", PAGE_LEVEL["pricey"])):
            fig.add_trace(go.Scatter(x=hx, y=conv(series), name=name,
                                     line={"color": color, "width": 2},
                                     hovertemplate="%{y:.1f} " + unit))
        style(fig, 300, legend=True)
        fig.update_layout(hovermode="x unified")
        st.plotly_chart(fig, width="stretch", theme="streamlit", config=CONFIG)
        st.caption("Each forecast was made before that day's prices were published.")

with tab_tbl:
    view = prices[prices.index >= bounds(today)[0]]
    st.dataframe(pd.DataFrame({
        "Time": view.index.tz_convert(TZ).strftime("%a %d %b %H:%M"),
        f"Price ({unit})": conv(view).round(2).to_numpy()}),
        hide_index=True, width="stretch", height=340)

st.caption("c/kWh includes 25.5% VAT, €/MWh is the wholesale price without VAT. Your retailer's "
           "margin, transfer fees and electricity tax are not included. Prices: ENTSO-E, with "
           "sahkotin.fi and porssisahko.net as backup. Weather: FMI, and forecasts by "
           "[Open-Meteo.com](https://open-meteo.com/) (CC BY 4.0).")
