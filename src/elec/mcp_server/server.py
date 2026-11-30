"""MCP server exposing the price data to AI agents (add-on 1).

Run: python -m elec.mcp_server.server   (stdio transport; add to Claude Desktop config to test)
"""

import pandas as pd
from mcp.server.fastmcp import FastMCP

from elec.analysis.cheapest import cheapest_window

mcp = FastMCP("fi-electricity-price")


def _load_prices(day: str) -> pd.Series:
    """TODO: read the given Helsinki-local day from spot_price."""
    raise NotImplementedError


@mcp.tool()
def get_prices(day: str) -> list[dict]:
    """Spot prices (EUR/MWh) for a day, YYYY-MM-DD, Finnish time."""
    s = _load_prices(day)
    return [{"ts": ts.isoformat(), "price_eur_mwh": float(p)} for ts, p in s.items()]


@mcp.tool()
def cheapest_hours(day: str, hours: float = 3) -> dict:
    """Cheapest contiguous window of `hours` on a day."""
    w = cheapest_window(_load_prices(day), hours)
    return {"start": w["start"].isoformat(), "end": w["end"].isoformat(), "avg_price": w["avg_price"]}


if __name__ == "__main__":
    mcp.run()
