"""Streamlit dashboard. Run: streamlit run dashboard/app.py"""

import pandas as pd
import streamlit as st
from sqlalchemy import text

from elec.analysis.cheapest import cheapest_window
from elec.db.conn import get_engine

st.set_page_config(page_title="FI electricity prices", page_icon="⚡", layout="wide")
st.title("⚡ Finnish electricity spot prices")


@st.cache_data(ttl=900)
def load(days: int = 7) -> pd.Series:
    q = text(
        "SELECT ts_utc, price_eur_mwh FROM spot_price "
        "WHERE ts_utc >= now() - make_interval(days => :d) ORDER BY ts_utc"
    )
    df = pd.read_sql(q, get_engine(), params={"d": days}, index_col="ts_utc")
    return df["price_eur_mwh"].astype(float)


prices = load()
if prices.empty:
    st.info("No data yet — run `python -m elec.ingest.prices` first.")
    st.stop()

st.line_chart(prices.tz_convert("Europe/Helsinki"))

w = cheapest_window(prices.tail(96), hours=3)  # last ~24h of 15-min slots
st.metric(
    "Cheapest 3h window (latest day)",
    f"{w['start'].tz_convert('Europe/Helsinki'):%a %H:%M}",
    f"{w['avg_price']:.1f} €/MWh avg",
)
# TODO: forecast vs actual chart, savings calculator (kWh slider), MAE vs baseline
