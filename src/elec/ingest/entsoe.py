"""ENTSO-E Transparency Platform: day-ahead prices (documentType A44) for Finland.

Docs: https://transparency.entsoe.eu/  → "RESTful API" user guide.
Token: register on the platform, then email transparency@entsoe.eu asking for "Restful API access".

Notes that bite people:
- Prices come in EUR/MWh, excluding VAT.
- Since 1 Oct 2025 the official resolution is PT15M; older data is PT60M. Same document can carry both.
- curveType A03 = points are *omitted* when the price equals the previous point → forward-fill.
- Max 1 year per request; errors come back as an Acknowledgement_MarketDocument with a <Reason>.
"""

from __future__ import annotations

import os
import xml.etree.ElementTree as ET

import pandas as pd

API_URL = "https://web-api.tp.entsoe.eu/api"
FI_DOMAIN = "10YFI-1--------U"

_RES = {"PT15M": pd.Timedelta(minutes=15), "PT30M": pd.Timedelta(minutes=30),
        "PT60M": pd.Timedelta(hours=1)}


class EntsoeError(RuntimeError):
    pass


def _strip_ns(root: ET.Element) -> ET.Element:
    """ENTSO-E bumps the namespace version now and then; drop namespaces so paths stay simple."""
    for el in root.iter():
        if "}" in el.tag:
            el.tag = el.tag.split("}", 1)[1]
    return root


def parse_a44(xml: str | bytes) -> pd.DataFrame:
    """Parse an A44 response into a DataFrame [ts_utc, price_eur_mwh, resolution].

    If the same slot appears at several resolutions, the finest resolution wins.
    """
    root = _strip_ns(ET.fromstring(xml))

    if root.tag == "Acknowledgement_MarketDocument":
        reason = root.findtext(".//Reason/text") or "unknown error"
        raise EntsoeError(reason)

    rows: list[dict] = []
    for period in root.iter("Period"):
        start = pd.Timestamp(period.findtext("timeInterval/start"))
        end = pd.Timestamp(period.findtext("timeInterval/end"))
        res_code = period.findtext("resolution")
        if res_code not in _RES:
            raise EntsoeError(f"unsupported resolution {res_code}")
        step = _RES[res_code]
        n_slots = int((end - start) / step)

        points = {
            int(p.findtext("position")): float(p.findtext("price.amount"))
            for p in period.iter("Point")
        }
        # forward-fill omitted positions (curveType A03)
        last = None
        for pos in range(1, n_slots + 1):
            if pos in points:
                last = points[pos]
            if last is None:
                continue
            rows.append({
                "ts_utc": start + (pos - 1) * step,
                "price_eur_mwh": last,
                "resolution": res_code,
                "_step": step,
            })

    if not rows:
        return pd.DataFrame(columns=["ts_utc", "price_eur_mwh", "resolution"])

    df = pd.DataFrame(rows)
    df["ts_utc"] = pd.to_datetime(df["ts_utc"], utc=True)
    df = (df.sort_values(["ts_utc", "_step"])
            .drop_duplicates("ts_utc", keep="first")   # finest resolution first
            .drop(columns="_step")
            .reset_index(drop=True))
    return df


def fetch_day_ahead(start: pd.Timestamp, end: pd.Timestamp, token: str | None = None,
                    domain: str = FI_DOMAIN) -> pd.DataFrame:
    """Fetch day-ahead prices for [start, end), chunked to ≤ 1 year per request."""
    from elec.ingest.http import get

    token = token or os.environ.get("ENTSOE_API_KEY")
    if not token:
        raise EntsoeError("ENTSOE_API_KEY missing — add it to .env")

    start, end = pd.Timestamp(start, tz="UTC"), pd.Timestamp(end, tz="UTC")
    frames = []
    chunk_start = start
    while chunk_start < end:
        chunk_end = min(chunk_start + pd.DateOffset(days=360), end)
        params = {
            "securityToken": token,
            "documentType": "A44",
            "in_Domain": domain,
            "out_Domain": domain,
            "periodStart": chunk_start.strftime("%Y%m%d%H%M"),
            "periodEnd": chunk_end.strftime("%Y%m%d%H%M"),
        }
        # errors are XML with a Reason, often with a 400 status → let parse_a44 raise them
        resp = get(API_URL, params=params, ok_status=(400,))
        df = parse_a44(resp.content)
        frames.append(df)
        chunk_start = chunk_end

    out = pd.concat(frames, ignore_index=True) if frames else parse_a44(b"<x/>")
    out = out[(out["ts_utc"] >= start) & (out["ts_utc"] < end)]
    return out.drop_duplicates("ts_utc").reset_index(drop=True)
