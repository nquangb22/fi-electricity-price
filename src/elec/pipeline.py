"""Daily pipeline: ingest all sources, then forecast. This is what the cron runs.

    python -m elec.pipeline                    # daily run (last few days + forecast)
    python -m elec.pipeline --backfill 2025-01-01   # first-time setup: history for everything

Each step is independent: a failing source is reported, the others still run, and the process
exits non-zero so GitHub Actions turns red (NFR-1, US-6). The last step checks that tomorrow's
prices arrived: without it, a run that starts before they are published looks like a success.
"""

from __future__ import annotations

import argparse
import os
import sys
import traceback

import pandas as pd

from elec.db import queries
from elec.db.conn import ensure_schema
from elec.forecast import model
from elec.ingest import grid, prices, weather, weather_forecast

# Published ~12:45 CET = 11:45 UTC (10:45 in summer). From this time on they must be there.
PRICES_DUE_UTC = pd.Timedelta(hours=12, minutes=30)


def check_tomorrow(now: pd.Timestamp) -> None:
    """Fail if tomorrow's (Helsinki) prices are incomplete although they are due; before that,
    only warn. "Tomorrow" follows the UTC date, so a late-evening run doesn't ask for prices
    that are published the day after."""
    today = now.normalize()
    day = (today + pd.Timedelta(days=1)).date()
    start, end = queries.helsinki_day_bounds(day)
    expected = int((end - start) / pd.Timedelta(minutes=15))      # 92/96/100 on DST days
    got = len(queries.load_day(day))
    if got >= expected:
        print(f"prices for {day}: all {expected} slots are in")
        return
    msg = f"prices for {day} are incomplete: {got} of {expected} slots"
    if now - today >= PRICES_DUE_UTC:
        raise RuntimeError(msg)
    # "::warning::" makes GitHub show the message on the run's summary page
    prefix = "::warning::" if os.environ.get("GITHUB_ACTIONS") else "WARNING: "
    print(f"{prefix}{msg}. This run started at {now:%H:%M} UTC, before they are due "
          "(12:30 UTC). Run it again later.")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Daily ingest + forecast")
    p.add_argument("--backfill", metavar="START", help="UTC date to backfill from")
    p.add_argument("--skip-forecast", action="store_true")
    a = p.parse_args(argv)

    started = pd.Timestamp.now(tz="UTC")
    ensure_schema()   # no-op on an existing DB; creates the tables on a fresh hosted one
    steps = [
        ("prices", lambda: prices.run(start=a.backfill)),
        ("weather", lambda: weather.run(start=a.backfill)),
        ("weather_forecast", lambda: weather_forecast.run(start=a.backfill)),
        ("grid", lambda: grid.run(start=a.backfill)),
    ]
    if not a.skip_forecast:
        steps.append(("forecast", lambda: model.predict_next()))
    steps.append(("check", lambda: check_tomorrow(started)))

    failed = []
    for name, step in steps:
        print(f"── {name}")
        try:
            step()
        except Exception:  # noqa: BLE001 — keep going, fail loudly at the end
            traceback.print_exc()
            failed.append(name)
    if failed:
        print(f"FAILED steps: {', '.join(failed)}", file=sys.stderr)
        return 1
    print("all steps ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
