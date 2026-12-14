"""Shared HTTP GET with retries + exponential backoff (NFR-8: API etiquette)."""

from __future__ import annotations

import time

import requests

USER_AGENT = "fi-electricity-price/0.1 (personal data project)"
RETRY_STATUS = {429, 500, 502, 503, 504}


def get(url: str, params: dict | None = None, headers: dict | None = None,
        timeout: int = 60, retries: int = 3, backoff: float = 2.0,
        ok_status: tuple[int, ...] = ()) -> requests.Response:
    """GET that retries on network errors and 429/5xx, then raises.

    `ok_status`: extra non-2xx codes the caller wants back instead of an exception
    (ENTSO-E returns error documents with a 400).
    """
    headers = {"User-Agent": USER_AGENT, **(headers or {})}
    for attempt in range(retries + 1):
        try:
            resp = requests.get(url, params=params, headers=headers, timeout=timeout)
        except (requests.ConnectionError, requests.Timeout):
            if attempt == retries:
                raise
        else:
            if resp.status_code not in RETRY_STATUS or attempt == retries:
                if resp.status_code not in ok_status:
                    resp.raise_for_status()
                return resp
        time.sleep(backoff * 2 ** attempt)
    raise RuntimeError("unreachable")
