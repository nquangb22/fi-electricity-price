"""MCP server exposing the price data to AI agents. All tools are read-only.

Run: python -m elec.mcp_server.server   (stdio transport)

Claude Desktop / Claude Code config:
    {"mcpServers": {"fi-electricity": {
        "command": "/path/to/fi-electricity-price/.venv/bin/python",
        "args": ["-m", "elec.mcp_server.server"],
        "env": {"DATABASE_URL": "postgresql://elec:elec@localhost:5432/elec"}}}}
"""

from __future__ import annotations

import pandas as pd
from mcp.server.mcpserver import MCPServer
from mcp.server.mcpserver.exceptions import ToolError as MCPToolError
from mcp.types import ToolAnnotations

from elec.analysis.cheapest import (
    cheapest_slots,
    cheapest_window,
    monthly_savings,
    to_consumer_c_kwh,
)
from elec.db import queries

TZ = "Europe/Helsinki"
FORECAST_MODEL = queries.FORECAST_MODEL
READ_ONLY = ToolAnnotations(read_only_hint=True, open_world_hint=False)

mcp = MCPServer(
    "fi-electricity-price",
    instructions=(
        "Finnish day-ahead electricity spot prices (15-min slots). Prices are wholesale "
        "EUR/MWh excl. VAT; c/kWh incl. 25.5% VAT is also given. Days are Europe/Helsinki "
        "dates (YYYY-MM-DD); 'today'/'tomorrow' are accepted. Tomorrow's prices are published "
        "around 14:00 Finnish time."
    ),
)


class ToolError(MCPToolError, ValueError):
    """Message is shown to the agent as-is (the SDK hides other exceptions)."""


def _parse_day(day: str) -> pd.Timestamp:
    today = pd.Timestamp.now(tz=TZ).normalize().tz_localize(None)
    aliases = {"today": today, "tomorrow": today + pd.Timedelta(days=1),
               "yesterday": today - pd.Timedelta(days=1)}
    if day.strip().lower() in aliases:
        return aliases[day.strip().lower()]
    try:
        return pd.Timestamp(day).normalize()
    except (ValueError, TypeError):
        raise ToolError(f"can't read day '{day}' — use YYYY-MM-DD, 'today' or 'tomorrow'")


def _load_prices(day: str) -> pd.Series:
    d = _parse_day(day)
    s = queries.load_day(d)
    if s.empty:
        hint = (" (published around 14:00 Finnish time the day before)"
                if d >= pd.Timestamp.now(tz=TZ).normalize().tz_localize(None) else "")
        raise ToolError(f"prices for {d:%Y-%m-%d} not published yet{hint}"
                        if hint else f"no prices stored for {d:%Y-%m-%d}")
    return s


def _local(ts: pd.Timestamp) -> str:
    return ts.tz_convert(TZ).isoformat()


@mcp.tool(annotations=READ_ONLY)
def get_prices(day: str) -> dict:
    """Spot prices for one Finnish day (YYYY-MM-DD, 'today' or 'tomorrow'), 15-min slots.
    Timestamps are Helsinki local time."""
    s = _load_prices(day)
    return {"day": f"{_parse_day(day):%Y-%m-%d}", "slots": len(s), "prices": [
        {"ts": _local(ts), "price_eur_mwh": round(float(p), 3),
         "price_c_kwh_incl_vat": round(float(to_consumer_c_kwh(p)), 3)}
        for ts, p in s.items()]}


@mcp.tool(annotations=READ_ONLY)
def cheapest_hours(day: str, hours: float = 3, contiguous: bool = True) -> dict:
    """Cheapest window of `hours` on a day. contiguous=False picks the cheapest individual
    15-min slots instead (for loads that can pause, e.g. a water heater)."""
    if not 0.25 <= hours <= 24:
        raise ToolError("hours must be between 0.25 and 24")
    s = _load_prices(day)
    day_avg = float(s.mean())
    if contiguous:
        w = cheapest_window(s, hours)
        out = {"start": _local(w["start"]), "end": _local(w["end"])}
    else:
        w = cheapest_slots(s, hours)
        out = {"slots": [_local(t) for t in w["slots"]]}
    return {**out, "avg_price_eur_mwh": round(w["avg_price"], 2),
            "avg_price_c_kwh_incl_vat": round(float(to_consumer_c_kwh(w["avg_price"])), 2),
            "day_avg_eur_mwh": round(day_avg, 2)}


@mcp.tool(annotations=READ_ONLY)
def get_forecast(day: str) -> dict:
    """Model forecast for a day whose prices are not published yet (latest issue), with
    P10/P90 band. Accuracy on the last 70 days: see the project README."""
    d = _parse_day(day)
    start, end = queries.helsinki_day_bounds(d)
    df = queries.load_forecasts(start, end)
    df = df[df["model"].str.startswith(FORECAST_MODEL)]
    if df.empty:
        raise ToolError(f"no forecast stored for {d:%Y-%m-%d} — forecasts are made once a day "
                        "for the first day without published prices")
    wide = df.pivot_table(index="target_ts_utc", columns="model", values="price_eur_mwh")
    issued = df.loc[df["model"] == FORECAST_MODEL, "issued_at"].max()
    return {"day": f"{d:%Y-%m-%d}", "model": FORECAST_MODEL, "issued_at": _local(issued),
            "forecast": [{"ts": _local(ts), "forecast_eur_mwh": round(r[FORECAST_MODEL], 2),
                          "p10": round(r.get(f"{FORECAST_MODEL}_p10", float("nan")), 2),
                          "p90": round(r.get(f"{FORECAST_MODEL}_p90", float("nan")), 2)}
                         for ts, r in wide.iterrows()]}


@mcp.tool(annotations=READ_ONLY)
def estimate_savings(kwh_per_day: float, hours: float = 3, days: int = 30) -> dict:
    """How much a household saves per month (EUR incl. VAT) by running `kwh_per_day` of
    flexible load in each day's cheapest `hours` window instead of at the day-average price,
    based on the last `days` days of real prices."""
    if kwh_per_day <= 0 or not 1 <= days <= 365:
        raise ToolError("kwh_per_day must be > 0 and days between 1 and 365")
    end = pd.Timestamp.now(tz=TZ).normalize()
    start = end - pd.Timedelta(days=days)
    r = monthly_savings(queries.load_prices(start.tz_convert("UTC"), end.tz_convert("UTC")),
                        kwh_per_day, hours)
    return {"eur_per_month": round(r["eur_per_month"], 2),
            "eur_per_day": round(r["eur_per_day"], 3), "days_used": r["days_used"],
            "note": "wholesale spread + VAT only; transfer fees and tax are per kWh and cancel"}


if __name__ == "__main__":
    mcp.run()
