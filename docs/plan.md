# Plan — ship before the Jan–Feb 2027 trainee pools

Week 1 slipped (Dec 1–7 untouched), so everything shifts one week and the MCP week merges into polish.

| Week | Focus | Done when | Status |
|---|---|---|---|
| 1 (Dec 7–13) | Price ingest for real: ENTSO-E parser, porssisahko fallback, CLI, local Postgres | `python -m elec.ingest.prices` fills `spot_price` on my Mac; 1-year ENTSO-E backfill done; CI green on GitHub | ✅ ENTSO-E backfill done (2025-01-01 →, 68k slots); CI green |
| 2 (Dec 14–20) | Fingrid + FMI ingest, hosted Postgres, daily cron live | All 3 sources in DB, cron writing every day | 🟡 all 3 sources since 2025-01-01, in local DB and Neon; cron live, waiting for 3 green days in a row |
| 3 (Dec 21–Jan 3) | Forecast: seasonal-naive → LightGBM (hour, weekday, temp, wind, load) | MAE vs baseline in README | ✅ pulled forward: 30.8 vs 58.3 €/MWh with weather forecasts (70 d to 16 Dec, ENTSO-E data) |
| 4 (Jan 4–10) | Dashboard + savings calc, deploy (Streamlit Community Cloud) | Public link works on phone | 🟡 deployed on Streamlit Community Cloud (reads Neon); redesigned for households 2026-12-16; public link loads at phone size, real phone still to check |
| 5 (Jan 11–17) | MCP server, README polish, screenshots, CV bullet with real numbers | Agent answers "cheapest 3h tomorrow"; repo public | ✅ MCP answers "cheapest 3 h tomorrow" over stdio; README polished; repo public (2026-12-16) |

Rule: something visible every week. Cut scope, not the deadline.
If short on time: drop FMI weather first, then LightGBM (ship baseline + dashboard + MCP).
