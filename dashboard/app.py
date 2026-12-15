"""Streamlit dashboard, trading-terminal style. Run: streamlit run dashboard/app.py"""

from __future__ import annotations

import html

import numpy as np
import pandas as pd
import plotly.graph_objects as go
import streamlit as st
from plotly.subplots import make_subplots

from elec.analysis.cheapest import cheapest_window, monthly_savings, to_consumer_c_kwh
from elec.analysis.market import day_stats, hourly_ladder, to_ohlc
from elec.db import queries
from elec.db.conn import get_engine

TZ = "Europe/Helsinki"
MODEL = "hgb_v1"

st.set_page_config(page_title="FI electricity prices", page_icon="⚡", layout="wide")

# ---------- theme tokens (light / dark follow the viewer's Streamlit theme) ----------
# Palette: validated categorical slots (blue, orange, aqua, red, violet) for both modes.
# Candles: up = hollow aqua, down = filled red — shape is the second channel for CVD.

DARK = (st.context.theme.type or "light") == "dark"
T = {
    "ink": "#f0efec" if DARK else "#0b0b0b",
    "ink2": "#c3c2b7" if DARK else "#52514e",
    "muted": "#898781",
    "grid": "#2c2c2a" if DARK else "#e1e0d9",
    "axis": "#383835" if DARK else "#c3c2b7",
    "border": "rgba(255,255,255,0.10)" if DARK else "rgba(11,11,11,0.10)",
    "panel": "rgba(255,255,255,0.03)" if DARK else "rgba(11,11,11,0.02)",
    "tip": "#1a1a19" if DARK else "#fcfcfb",
    "price": "#3987e5" if DARK else "#2a78d6",
    "forecast": "#d95926" if DARK else "#eb6834",
    "up": "#199e70" if DARK else "#1baf7a",
    "down": "#e66767" if DARK else "#e34948",
    "wind": "#9085e9" if DARK else "#6250d6",
    "good": "#0ca30c" if DARK else "#006300",     # delta text: price fell (good for buyers)
    "bad": "#e66767" if DARK else "#d03b3b",      # delta text: price rose
    "mid": "#383835" if DARK else "#f0efec",      # diverging midpoint
}
# Sequential blue ramp (light → dark); in dark mode the low end sits near the surface.
BLUE_RAMP = ["#cde2fb", "#9ec5f4", "#6da7ec", "#3987e5", "#256abf", "#184f95", "#0d366b"]
SEQ = BLUE_RAMP[::-1] if DARK else BLUE_RAMP

st.markdown(f"""
<style>
.block-container {{ padding-top: 2.4rem; padding-bottom: 2rem; }}
.tk {{ display:flex; flex-wrap:wrap; gap:1.2rem 2.4rem; align-items:flex-end;
      padding: 1rem 1.2rem; border:1px solid {T['border']}; border-radius:12px;
      background:{T['panel']}; margin-bottom: .8rem; }}
.tk .sym {{ font-weight:700; letter-spacing:.04em; color:{T['ink']}; font-size:.95rem; }}
.tk .sub {{ color:{T['muted']}; font-size:.78rem; }}
.tk .px {{ font-size:3rem; font-weight:650; line-height:1; color:{T['ink']}; }}
.tk .unit {{ color:{T['ink2']}; font-size:1rem; margin-left:.35rem; }}
.tk .chg {{ font-size:1rem; font-weight:600; margin-left:.8rem; }}
.tk .cells {{ display:flex; flex-wrap:wrap; gap:.6rem 1.8rem; }}
.tk .cell .k {{ color:{T['muted']}; font-size:.72rem; text-transform:uppercase; letter-spacing:.06em; }}
.tk .cell .v {{ color:{T['ink']}; font-size:1.05rem; font-weight:600; }}
.panel {{ border:1px solid {T['border']}; border-radius:12px; background:{T['panel']};
         padding:.8rem .9rem; margin-bottom:.8rem; }}
.panel h4 {{ margin:0 0 .5rem 0; font-size:.78rem; text-transform:uppercase; letter-spacing:.06em;
            color:{T['muted']}; font-weight:600; }}
.panel table {{ width:100%; border-collapse:collapse; font-variant-numeric: tabular-nums; }}
.panel td {{ padding:.18rem 0; color:{T['ink']}; font-size:.88rem; border:none; }}
.panel td.k {{ color:{T['ink2']}; }}
.panel td.r {{ text-align:right; }}
.bar {{ height:6px; border-radius:3px; }}
.legend-note {{ color:{T['muted']}; font-size:.75rem; margin-top:.4rem; }}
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
def load_grid(start: pd.Timestamp, end: pd.Timestamp) -> pd.DataFrame:
    return queries.load_grid(start, end, engine=engine())


@st.cache_data(ttl=900)
def last_updated() -> dict:
    return queries.last_updated(engine=engine())


def bounds(day):
    return queries.helsinki_day_bounds(day)


now = pd.Timestamp.now(tz=TZ)
now_utc = now.tz_convert("UTC")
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

prices = load_prices(bounds(today - pd.Timedelta(days=45))[0], bounds(day_after)[1])
fc_all = load_forecasts(bounds(today - pd.Timedelta(days=15))[0], bounds(day_after)[1])
grid = load_grid(bounds(today - pd.Timedelta(days=31))[0], bounds(tomorrow)[1])


def day_slice(s: pd.Series, day) -> pd.Series:
    a, b = bounds(day)
    return s[(s.index >= a) & (s.index < b)]


p_today, p_tom = day_slice(prices, today), day_slice(prices, tomorrow)
tomorrow_out = len(p_tom) >= 92
forecast_day = day_after if tomorrow_out else tomorrow


def forecast_wide(day) -> pd.DataFrame:
    a, b = bounds(day)
    f = fc_all[(fc_all["target_ts_utc"] >= a) & (fc_all["target_ts_utc"] < b)]
    if f.empty:
        return pd.DataFrame()
    return f.pivot_table(index="target_ts_utc", columns="model", values="price_eur_mwh")


fw = forecast_wide(forecast_day)


# ---------- controls (toolbar under the ticker; ticker is filled in once values are known) ----------

ticker = st.empty()
c = st.columns([1.3, 1.3, 1.1, 1.6])
unit = c[0].segmented_control("Unit", ["c/kWh", "€/MWh"], default="c/kWh",
                              help="c/kWh incl. 25.5 % VAT is what households see (energy part "
                                   "only). €/MWh excl. VAT is the wholesale market price.")
frame = c[1].segmented_control("Range", ["1D", "2D", "1W", "1M"], default="2D")
interval = c[2].segmented_control("Candles", ["15m", "1h", "4h"], default="1h")
hours = c[3].segmented_control("Window", [1, 2, 3, 4, 6], default=3,
                               format_func=lambda h: f"{h} h",
                               help="Length of the cheapest-window search (e.g. 3 h of EV charging)")
unit, frame, interval, hours = unit or "c/kWh", frame or "2D", interval or "1h", hours or 3
consumer = unit == "c/kWh"
dec = 2 if consumer else 1


def conv(x):
    return to_consumer_c_kwh(x) if consumer else x


def num(x, sign=False) -> str:
    return f"{conv(x):+.{dec}f}" if sign else f"{conv(x):.{dec}f}"


def hm(ts) -> str:
    return f"{ts.tz_convert(TZ):%H:%M}"


# ---------- ticker header ----------

past = prices[prices.index <= now_utc]
cur = float(past.iloc[-1]) if not past.empty else np.nan
prev = float(past.iloc[-2]) if len(past) > 1 else np.nan
st_today = day_stats(p_today)
upcoming = prices[prices.index >= now_utc.floor("15min")]
best = cheapest_window(upcoming, hours) if len(upcoming) >= hours * 4 else None

chg = conv(cur) - conv(prev)
pct = (cur - prev) / abs(prev) if prev else np.nan
arrow, chg_col = ("▲", T["good"]) if chg > 0 else ("▼", T["bad"]) if chg < 0 else ("■", T["muted"])
fetched = meta["fetched"].tz_convert(TZ) if meta["fetched"] is not None else None


def cell(k: str, v: str) -> str:
    return f'<div class="cell"><div class="k">{html.escape(k)}</div><div class="v">{v}</div></div>'


cells = [cell("Day high", num(st_today["high"])), cell("Day low", num(st_today["low"])),
         cell("Day avg", num(st_today["avg"]))] if st_today else []
if tomorrow_out:
    d = conv(p_tom.mean()) - conv(p_today.mean())
    cells.append(cell("Tomorrow avg", f'{num(p_tom.mean())} <span style="color:'
                      f'{T["good"] if d > 0 else T["bad"]};font-size:.85rem">{d:+.{dec}f}</span>'))
else:
    cells.append(cell("Tomorrow", "≈ 14:00 release"))
if best:
    day_lbl = "today" if best["start"].tz_convert(TZ).normalize().tz_localize(None) == today \
        else f"{best['start'].tz_convert(TZ):%a}"
    cells.append(cell(f"Best {hours} h ahead", f"{hm(best['start'])}–{hm(best['end'])} "
                      f'<span style="color:{T["muted"]};font-size:.85rem">{day_lbl}</span>'))

pct_txt = f" ({pct:+.1%})" if np.isfinite(pct) and abs(prev) > 0.5 else ""
ticker.markdown(f"""
<div class="tk">
  <div>
    <div class="sym">FI · SPOT</div>
    <div class="sub">Day-ahead · Finland · 15-min slots
      {f'· updated {fetched:%a %d %b %H:%M}' if fetched else ''}</div>
    <div style="margin-top:.45rem">
      <span class="px">{num(cur) if np.isfinite(cur) else '–'}</span><span class="unit">{unit}</span>
      <span class="chg" style="color:{chg_col}">{arrow} {abs(chg):.{dec}f}{pct_txt}</span>
    </div>
    <div class="sub">now ({hm(past.index[-1]) if not past.empty else '–'} slot) vs previous 15 min</div>
  </div>
  <div class="cells">{''.join(cells)}</div>
</div>""", unsafe_allow_html=True)


# ---------- chart helpers ----------

FONT = "system-ui, -apple-system, 'Segoe UI', sans-serif"
CONFIG = {"displayModeBar": False, "scrollZoom": False}


def style(fig: go.Figure, height: int, legend: bool = True) -> go.Figure:
    fig.update_layout(
        height=height, paper_bgcolor="rgba(0,0,0,0)", plot_bgcolor="rgba(0,0,0,0)",
        font={"family": FONT, "color": T["ink2"], "size": 12},
        margin={"l": 8, "r": 64, "t": 28 if legend else 8, "b": 8},
        hovermode="x unified", showlegend=legend,
        hoverlabel={"bgcolor": T["tip"], "font": {"color": T["ink"], "family": FONT},
                    "bordercolor": T["border"]},
        legend={"orientation": "h", "x": 0, "y": 1.0, "yanchor": "bottom", "traceorder": "normal",
                "font": {"color": T["ink2"]}, "bgcolor": "rgba(0,0,0,0)"},
    )
    fig.update_xaxes(showgrid=False, linecolor=T["axis"], tickcolor=T["axis"],
                     tickfont={"color": T["muted"]}, showspikes=True, spikemode="across",
                     spikethickness=1, spikecolor=T["muted"], spikedash="solid", spikesnap="cursor")
    fig.update_yaxes(gridcolor=T["grid"], gridwidth=1, zeroline=False, side="right",
                     tickfont={"color": T["muted"]}, showline=False, ticks="")
    return fig


def add_band(fig, wide, row=None, col=None):
    if f"{MODEL}_p10" not in wide:
        return
    x = wide.index.tz_convert(TZ)
    kw = {"row": row, "col": col} if row else {}
    fig.add_trace(go.Scatter(x=x, y=conv(wide[f"{MODEL}_p90"]), line={"width": 0},
                             line_shape="hv", showlegend=False, hoverinfo="skip"), **kw)
    fig.add_trace(go.Scatter(x=x, y=conv(wide[f"{MODEL}_p10"]), line={"width": 0},
                             line_shape="hv", fill="tonexty", name="P10–P90", legendrank=3,
                             fillcolor=_rgba(T["forecast"], 0.12), hoverinfo="skip"), **kw)


def _rgba(hex_: str, a: float) -> str:
    h = hex_.lstrip("#")
    return f"rgba({int(h[0:2], 16)},{int(h[2:4], 16)},{int(h[4:6], 16)},{a})"


def window_rect(fig, w, row=1):
    fig.add_vrect(x0=w["start"].tz_convert(TZ), x1=w["end"].tz_convert(TZ), row=row, col=1,
                  fillcolor=T["muted"], opacity=0.13, line_width=0, layer="below")


def window_legend(fig, label, rank, row=1):
    """vrects can't appear in a legend, so add a legend-only square in the same colour."""
    fig.add_trace(go.Scatter(x=[None], y=[None], mode="markers", name=label, legendrank=rank,
                             marker={"symbol": "square", "size": 12, "color": T["muted"],
                                     "opacity": 0.35}, hoverinfo="skip"), row=row, col=1)


# ---------- main chart + side panel ----------

days_back = {"1D": 0, "2D": 0, "1W": 6, "1M": 29}[frame]
x_start = bounds(today - pd.Timedelta(days=days_back))[0]
last_day = today if frame == "1D" else (tomorrow if tomorrow_out else today)
show_fc = frame != "1D" and not fw.empty
x_end = bounds(forecast_day if show_fc else last_day)[1]
view = prices[(prices.index >= x_start) & (prices.index < bounds(last_day)[1])]

main, side = st.columns([3.3, 1], gap="medium")

with main:
    fig = make_subplots(rows=2, cols=1, shared_xaxes=True, row_heights=[0.78, 0.22],
                        vertical_spacing=0.04)
    if interval == "15m":
        fig.add_trace(go.Scatter(x=view.index.tz_convert(TZ), y=conv(view), name="Spot 15m",
                                 line={"color": T["price"], "width": 2}, line_shape="hv",
                                 legendrank=1,
                                 hovertemplate="%{y:." + str(dec) + "f} " + unit + "<extra></extra>"),
                      row=1, col=1)
    else:
        o = to_ohlc(view, interval)
        fig.add_trace(go.Candlestick(
            x=o.index, open=conv(o["open"]), high=conv(o["high"]), low=conv(o["low"]),
            close=conv(o["close"]), name=f"Spot {interval}", whiskerwidth=0,
            legendrank=1,
            increasing={"line": {"color": T["up"], "width": 1.2}, "fillcolor": "rgba(0,0,0,0)"},
            decreasing={"line": {"color": T["down"], "width": 1.2}, "fillcolor": T["down"]}),
            row=1, col=1)
    if show_fc:
        # in candle mode the forecast follows the candle interval: a dashed 15-min step line
        # breaks into fragments, an hourly one reads as a clean projection
        fwv = fw if interval == "15m" else \
            fw.set_axis(fw.index.tz_convert(TZ)).resample(interval).mean()
        add_band(fig, fwv, row=1, col=1)
        fig.add_trace(go.Scatter(x=fwv.index.tz_convert(TZ), y=conv(fwv[MODEL]), legendrank=2,
                                 name=f"Forecast {forecast_day:%a}", line_shape="hv",
                                 line={"color": T["forecast"], "width": 2, "dash": "dash"},
                                 hovertemplate="%{y:." + str(dec) + "f} " + unit + " (forecast)"
                                               "<extra></extra>"), row=1, col=1)
    if frame in ("1D", "2D"):
        for dp in (p_today, p_tom if frame == "2D" else pd.Series(dtype=float)):
            if len(dp) >= 92:
                window_rect(fig, cheapest_window(dp, hours))
        if show_fc:
            window_rect(fig, cheapest_window(fw[MODEL], hours))
        window_legend(fig, f"Cheapest {hours} h", rank=4)
    fig.add_vline(x=now.to_pydatetime(), line_width=1, line_color=T["muted"])
    if np.isfinite(cur):   # last-price tag on the price axis, like a trading terminal
        tag_col = T["up"] if chg > 0 else T["down"] if chg < 0 else T["muted"]
        fig.add_hline(y=conv(cur), line_width=1, line_color=_rgba(tag_col, 0.6), row=1, col=1)
        fig.add_annotation(x=1, xref="paper", xanchor="left", y=conv(cur), yref="y",
                           text=f"<b>{num(cur)}</b>", showarrow=False, bgcolor=tag_col,
                           font={"color": "#ffffff", "size": 11}, borderpad=3)

    g = grid[(grid.index >= x_start) & (grid.index < x_end)] if not grid.empty else grid
    if not g.empty:
        if frame == "1M":
            g = g.resample("1h").mean()
        gx = g.index.tz_convert(TZ)
        if "wind_mw" in g:
            fig.add_trace(go.Scatter(x=gx, y=g["wind_mw"], name="Wind MW", legendrank=5,
                                     line={"color": T["wind"], "width": 1.5}, fill="tozeroy",
                                     fillcolor=_rgba(T["wind"], 0.10),
                                     hovertemplate="%{y:,.0f} MW wind<extra></extra>"), row=2, col=1)
        if "consumption_mw" in g:
            fig.add_trace(go.Scatter(x=gx, y=g["consumption_mw"], name="Load MW", legendrank=6,
                                     line={"color": T["muted"], "width": 1.5},
                                     hovertemplate="%{y:,.0f} MW load<extra></extra>"), row=2, col=1)
    style(fig, 600)
    fig.update_layout(xaxis_rangeslider_visible=False)
    fig.update_xaxes(range=[x_start.tz_convert(TZ), x_end.tz_convert(TZ)])
    fig.update_yaxes(title={"text": unit, "font": {"color": T["muted"], "size": 11}}, row=1, col=1)
    fig.update_yaxes(title={"text": "MW", "font": {"color": T["muted"], "size": 11}},
                     tickformat="~s", row=2, col=1)
    st.plotly_chart(fig, width="stretch", theme=None, config=CONFIG)
    if not tomorrow_out:
        st.caption("Tomorrow's prices are published around **14:00** Finnish time — until then "
                   "the dashed orange line is the model's forecast.")

    with st.expander("Data table (15-min prices)"):
        tbl = pd.DataFrame({"Time (Helsinki)": view.index.tz_convert(TZ).strftime("%a %d %b %H:%M"),
                            f"Price ({unit})": conv(view).round(dec).to_numpy()})
        st.dataframe(tbl.iloc[::-1], hide_index=True, width="stretch", height=280)


def stats_table(rows: list[tuple[str, str]]) -> str:
    return "<table>" + "".join(f'<tr><td class="k">{html.escape(k)}</td><td class="r">{v}</td></tr>'
                               for k, v in rows) + "</table>"


with side:
    # Next hours ladder — bar colour = diverging vs today's average (blue cheaper, red dearer).
    lad = hourly_ladder(prices, now_utc, hours=12)
    if not lad.empty:
        ref = p_today.mean() if not p_today.empty else lad.mean()
        lo, hi = float(lad.min()), float(lad.max())
        in_best = set()
        if best:
            in_best = {t for t in lad.index
                       if best["start"].tz_convert(TZ) <= t < best["end"].tz_convert(TZ)}
        rows = []
        for t, v in lad.items():
            rel = (v - ref) / abs(ref) if ref else 0
            col = T["mid"] if abs(rel) < 0.05 else (T["price"] if rel < 0 else T["down"])
            width = 12 + 88 * ((v - lo) / (hi - lo) if hi > lo else 0.5)
            mark = "◆ " if t in in_best else ""
            rows.append(
                f'<tr><td class="k">{mark}{t:%H:%M}</td>'
                f'<td style="width:45%"><div class="bar" style="width:{width:.0f}%;'
                f'background:{col}"></div></td><td class="r">{num(v)}</td></tr>')
        st.markdown(f'<div class="panel"><h4>Next hours · avg {unit}</h4><table>{"".join(rows)}'
                    f'</table><div class="legend-note">Bar: <span style="color:{T["ink2"]}">'
                    f'blue</span> below today\'s average, <span style="color:{T["ink2"]}">red</span>'
                    f' above · ◆ best {hours} h window</div></div>', unsafe_allow_html=True)

    if st_today:   # one compact session table: today | tomorrow
        st_tom = day_stats(p_tom) if tomorrow_out else {}

        def v(stats, key, fmt=num):
            return fmt(stats[key]) if stats else "–"

        def at(stats, key):
            return (f' <span style="color:{T["muted"]};font-size:.75rem">{hm(stats[key])}</span>'
                    if stats else "")

        head = (f'<tr><td></td><td class="r k">{today:%a %d}</td>'
                f'<td class="r k">{tomorrow:%a %d}</td></tr>')
        rows = [("Open", v(st_today, "open"), v(st_tom, "open")),
                ("High", v(st_today, "high") + at(st_today, "high_at"),
                 v(st_tom, "high") + at(st_tom, "high_at")),
                ("Low", v(st_today, "low") + at(st_today, "low_at"),
                 v(st_tom, "low") + at(st_tom, "low_at")),
                ("Average", v(st_today, "avg"), v(st_tom, "avg")),
                ("Range", v(st_today, "range"), v(st_tom, "range")),
                ("Volatility σ", v(st_today, "std"), v(st_tom, "std")),
                ("Neg. slots", str(st_today["negative_slots"]),
                 str(st_tom["negative_slots"]) if st_tom else "–")]
        body = "".join(f'<tr><td class="k">{html.escape(k)}</td><td class="r">{a}</td>'
                       f'<td class="r">{b}</td></tr>' for k, a, b in rows)
        note = "" if tomorrow_out else \
            '<div class="legend-note">Tomorrow is published around 14:00.</div>'
        st.markdown(f'<div class="panel"><h4>Session · {unit}</h4><table>{head}{body}</table>'
                    f'{note}</div>', unsafe_allow_html=True)


# ---------- analysis tabs ----------

tab_fc, tab_acc, tab_heat, tab_save = st.tabs(["Forecast", "Model accuracy", "Heatmap", "Savings"])

with tab_fc:
    if fw.empty:
        st.info("No forecast for the next unpublished day yet — the daily run makes one after "
                "prices are published (`python -m elec.pipeline`).")
    else:
        issued = fc_all.loc[(fc_all["model"] == MODEL)
                            & (fc_all["target_ts_utc"] >= bounds(forecast_day)[0]), "issued_at"].max()
        wf = cheapest_window(fw[MODEL], hours)
        k = st.columns(4)
        k[0].metric(f"Forecast avg · {forecast_day:%a %d %b}", f"{num(fw[MODEL].mean())} {unit}")
        k[1].metric("Forecast high", f"{num(fw[MODEL].max())} {unit}")
        k[2].metric("Forecast low", f"{num(fw[MODEL].min())} {unit}")
        k[3].metric(f"Likely cheapest {hours} h", f"{hm(wf['start'])}–{hm(wf['end'])}")
        fig = go.Figure()
        add_band(fig, fw)
        fig.add_trace(go.Scatter(x=fw.index.tz_convert(TZ), y=conv(fw[MODEL]), name="Forecast",
                                 line={"color": T["forecast"], "width": 2}, line_shape="hv",
                                 hovertemplate="%{y:." + str(dec) + "f} " + unit + "<extra></extra>"))
        fig.add_vrect(x0=wf["start"].tz_convert(TZ), x1=wf["end"].tz_convert(TZ),
                      fillcolor=T["muted"], opacity=0.13, line_width=0, layer="below",
                      annotation={"text": f"likely cheapest {hours} h",
                                  "font": {"size": 11, "color": T["ink2"]}},
                      annotation_position="top left")
        st.plotly_chart(style(fig, 320), width="stretch", theme=None, config=CONFIG)
        st.caption(f"Issued {issued.tz_convert(TZ):%a %d %b %H:%M}, before the day's auction "
                   "result. The band is P10–P90 — it covered only ~57 % of real prices in the "
                   "backtest, so treat it as indicative.")

with tab_acc:
    s14, e14 = bounds(today - pd.Timedelta(days=14))[0], bounds(today)[1]
    hist = fc_all[(fc_all["target_ts_utc"] >= s14) & (fc_all["target_ts_utc"] < e14)]
    if hist.empty:
        st.info("No past forecasts yet — run `python -m elec.forecast.model backtest`.")
    else:
        wide = hist.pivot_table(index="target_ts_utc", columns="model", values="price_eur_mwh")
        actual = prices.reindex(wide.index)

        def mae(col):
            if col not in wide:
                return np.nan
            d = pd.concat([actual, wide[col]], axis=1).dropna()
            return float((d.iloc[:, 0] - d.iloc[:, 1]).abs().mean())

        m_model, m_week, m_day = mae(MODEL), mae("seasonal_naive"), mae("naive_1d")
        k = st.columns(4)
        k[0].metric("Model MAE · 14 days", f"{m_model:.1f} €/MWh")
        k[1].metric("Baseline: yesterday", f"{m_day:.1f} €/MWh")
        k[2].metric("Baseline: last week", f"{m_week:.1f} €/MWh")
        best_base = np.nanmin([m_day, m_week])
        k[3].metric("Model vs best baseline", f"{1 - m_model / best_base:.0%} lower error")

        x = wide.index.tz_convert(TZ)
        fig = go.Figure()
        fig.add_trace(go.Scatter(x=x, y=conv(actual), name="Actual",
                                 line={"color": T["price"], "width": 1.5}, line_shape="hv"))
        fig.add_trace(go.Scatter(x=x, y=conv(wide[MODEL]), name="Model forecast",
                                 line={"color": T["forecast"], "width": 1.5}, line_shape="hv"))
        st.plotly_chart(style(fig, 320), width="stretch", theme=None, config=CONFIG)

        err = (pd.concat([actual.rename("a"), wide], axis=1).dropna(subset=["a", MODEL]))
        err.index = err.index.tz_convert(TZ)
        daily = pd.DataFrame({
            "Model": (err[MODEL] - err["a"]).abs().groupby(err.index.date).mean(),
            "Baseline: yesterday": (err["naive_1d"] - err["a"]).abs().groupby(err.index.date).mean()
            if "naive_1d" in err else np.nan})
        fig = go.Figure()
        fig.add_trace(go.Bar(x=daily.index, y=daily["Baseline: yesterday"], name="Baseline: yesterday",
                             marker={"color": T["muted"], "cornerradius": 4},
                             hovertemplate="%{y:.1f} €/MWh<extra>baseline</extra>"))
        fig.add_trace(go.Bar(x=daily.index, y=daily["Model"], name="Model",
                             marker={"color": T["forecast"], "cornerradius": 4},
                             hovertemplate="%{y:.1f} €/MWh<extra>model</extra>"))
        style(fig, 240)
        fig.update_layout(barmode="group", bargap=0.45, bargroupgap=0.12)
        fig.update_yaxes(title={"text": "daily MAE €/MWh", "font": {"color": T["muted"], "size": 11}})
        st.plotly_chart(fig, width="stretch", theme=None, config=CONFIG)
        st.caption("MAE = average size of the miss per 15-min slot (wholesale €/MWh). Forecasts "
                   "are issued at 09:00 UTC the day before, before prices are published — "
                   "walk-forward, no peeking.")

with tab_heat:
    h = prices[(prices.index >= bounds(today - pd.Timedelta(days=29))[0])
               & (prices.index < bounds(last_day)[1])]
    if h.empty:
        st.info("Not enough data for the heatmap.")
    else:
        hourly = to_ohlc(h, "1h")["mean"]
        mat = pd.DataFrame({"day": hourly.index.date, "hour": hourly.index.hour,
                            "v": conv(hourly.to_numpy())}).pivot_table(
            index="day", columns="hour", values="v", aggfunc="mean")
        zmin, zmax = np.nanpercentile(mat.values, [2, 98])
        fig = go.Figure(go.Heatmap(
            z=mat.values, x=[f"{c:02d}" for c in mat.columns], y=[f"{d:%a %d %b}" for d in mat.index],
            colorscale=[[i / (len(SEQ) - 1), c] for i, c in enumerate(SEQ)],
            zmin=zmin, zmax=zmax, xgap=1, ygap=1,
            colorbar={"title": {"text": unit, "font": {"color": T["muted"]}},
                      "tickfont": {"color": T["muted"]}, "thickness": 10, "outlinewidth": 0},
            hovertemplate="%{y} %{x}:00 · %{z:." + str(dec) + "f} " + unit + "<extra></extra>"))
        style(fig, 640, legend=False)
        fig.update_layout(hovermode="closest", margin={"l": 84, "r": 8, "t": 8, "b": 48})
        fig.update_xaxes(showspikes=False, title={"text": "hour of day (Helsinki)",
                                                  "font": {"color": T["muted"], "size": 11}})
        fig.update_xaxes(type="category", tickfont={"color": T["muted"]}, showticklabels=True)
        fig.update_yaxes(showspikes=False, autorange="reversed", side="left", showgrid=False,
                         type="category", tickfont={"color": T["muted"]}, ticks="")
        st.plotly_chart(fig, width="stretch", theme=None, config=CONFIG)
        st.caption(f"Hourly average price, last 30 days. {'Brighter' if DARK else 'Darker'} = "
                   "more expensive (colour scale clipped at the 2nd–98th percentile so spikes "
                   "don't wash it out).")

with tab_save:
    cc = st.columns(2)
    kwh = cc[0].slider("Flexible load per day (kWh)", 1, 40, 10,
                       help="EV charging ≈ 10 kWh/day, sauna ≈ 6–8 kWh, laundry + dishwasher ≈ 2–3 kWh")
    period = cc[1].segmented_control("Based on the last", [7, 14, 30], default=30,
                                     format_func=lambda dd: f"{dd} days") or 30
    hist_prices = prices[(prices.index >= bounds(today - pd.Timedelta(days=period))[0])
                         & (prices.index < bounds(today)[1])]
    try:
        sv = monthly_savings(hist_prices, kwh, hours)
        k = st.columns(3)
        k[0].metric("Saving per month", f"{sv['eur_per_month']:.2f} €")
        k[1].metric("Per day", f"{sv['eur_per_day']:.2f} €")
        k[2].metric(f"Cheapest {hours} h vs day average",
                    f"{to_consumer_c_kwh(sv['avg_best_window_eur_mwh']):.2f} c/kWh",
                    f"{to_consumer_c_kwh(sv['avg_best_window_eur_mwh'] - sv['avg_price_eur_mwh']):.2f}"
                    " c/kWh", delta_color="inverse")
        dd = sv["daily"]
        fig = go.Figure(go.Bar(x=pd.to_datetime(dd["day"]), y=dd["saving_eur"], name="€ saved",
                               marker={"color": T["price"], "cornerradius": 4},
                               hovertemplate="%{x|%a %d %b}: %{y:.2f} €<extra></extra>"))
        style(fig, 240, legend=False)
        fig.update_layout(bargap=0.45)
        fig.update_yaxes(title={"text": "€ saved per day", "font": {"color": T["muted"], "size": 11}})
        st.plotly_chart(fig, width="stretch", theme=None, config=CONFIG)
        st.caption(f"Running {kwh} kWh/day in each day's cheapest {hours} h window instead of at "
                   "the day-average price. Includes VAT; transfer fees and electricity tax are per "
                   "kWh, so they don't change when you shift load.")
    except ValueError as e:
        st.info(f"Not enough data for the calculator: {e}")

st.divider()
st.caption("Sources: day-ahead prices ENTSO-E Transparency Platform (fallback sahkotin.fi / "
           "porssisahko.net), weather FMI open data, grid data Fingrid. Wholesale prices exclude "
           "retailer margin, transfer and tax. Code: fi-electricity-price.")
