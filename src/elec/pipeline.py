"""Daily pipeline: ingest all sources, then forecast. This is what the cron runs.

    python -m elec.pipeline                    # daily run (last few days + forecast)
    python -m elec.pipeline --backfill 2025-01-01   # first-time setup: history for everything

Each step is independent: a failing source is reported, the others still run, and the process
exits non-zero so GitHub Actions turns red (NFR-1, US-6).
"""

from __future__ import annotations

import argparse
import sys
import traceback

from elec.db.conn import ensure_schema
from elec.forecast import model
from elec.ingest import grid, prices, weather, weather_forecast


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description="Daily ingest + forecast")
    p.add_argument("--backfill", metavar="START", help="UTC date to backfill from")
    p.add_argument("--skip-forecast", action="store_true")
    a = p.parse_args(argv)

    ensure_schema()   # no-op on an existing DB; creates the tables on a fresh hosted one
    steps = [
        ("prices", lambda: prices.run(start=a.backfill)),
        ("weather", lambda: weather.run(start=a.backfill)),
        ("weather_forecast", lambda: weather_forecast.run(start=a.backfill)),
        ("grid", lambda: grid.run(start=a.backfill)),
    ]
    if not a.skip_forecast:
        steps.append(("forecast", lambda: model.predict_next()))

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
