# Notes – fi-electricity-price

## Log
- 2026-11-30: project created from template, skeleton + tests
- 2026-12-07: ENTSO-E A44 parser (15-min + hourly, A03 gap fill, error docs), porssisahko parser (VAT removed), ingest CLI with --dry-run / backfill, validation, 11 tests green
- 2026-12-13: everything wired end-to-end on real data: sahkotin backfill (68k slots since 2025-01-01), FMI weather, Fingrid client (untested, no key), HistGB forecast + walk-forward backtest (MAE 42.9 vs 55.9 yesterday-naive vs 69.9 seasonal-naive, 70 days), dashboard (all FR-27…31), MCP server (4 tools, tested over stdio), daily `elec.pipeline`, 28 tests green
- 2026-12-15: ENTSO-E token in; backfill 2025-01-01 → 2026-12-16 (68,636 slots, all `entsoe` now). Hourly (pre-Oct-2025) prices spread over their 4 quarters on ingest; sahkotin's quarters matched ENTSO-E exactly (19,650/19,650). Backtest on ENTSO-E data (8 Oct – 16 Dec): MAE 43.0 vs 58.3 yesterday-naive vs 69.8 seasonal-naive. Daily pipeline green with `auto` → entsoe. 29 tests
- 2026-12-15: Fingrid key in; datasets 124/75 confirmed (both 15 min); backfill 2025-01-01 → now (~68.5k rows each). Fixed pagination (API only sends `nextPage` on page 1 → stopped at 40k rows). Grid actuals as features: MAE 45.3 vs 42.8 without → disabled (`USE_GRID_ACTUALS`). Pipeline creates missing tables (`ensure_schema`) for the hosted DB. 30 tests
- 2026-12-15: Neon (project polished-night-77944447, eu-central-1, Postgres 18) linked with `neon init`; local data copied over (pg_dump → psql, row counts match); daily pipeline runs green against Neon via the pooled URL
- 2026-12-15: GitHub secrets set, first `ingest.yml` run green on Neon. Dashboard deployed to Streamlit Community Cloud (root `requirements.txt` = `.[dashboard]`, secret `DATABASE_URL`, Python 3.12)
- 2026-12-15: dashboard redesigned as a trading terminal: ticker header, hourly OHLC candles (hollow up / filled down, DST-safe via `analysis/market.py`), timeframe + interval toolbar, forecast as dashed projection, last-price tag, Fingrid wind/load panel, next-hours ladder, session stats, tabs (forecast, accuracy, heatmap, savings); light/dark follow the system with a validated palette. 35 tests
- 2026-12-16: first scheduled run was green but started at 06:01 UTC instead of 12:30, so it missed the next day's prices → added a backup run at 15:17 UTC
- 2026-12-16: dashboard redesigned for households, replacing the trading terminal: navy band with a plain-language headline ("Electricity is cheap until 07:00"), key figures and hourly bars (mint cheap / slate average / coral expensive, vs today's average); below it a schedule for car, sauna, laundry and dishwasher, savings per month, and tabs for typical day, forecast, accuracy and price table. Hanken Grotesk, light/dark themes in `.streamlit/config.toml`. Candles, session stats, heatmap and the wind/load panel removed. New `tests/test_dashboard.py` runs the whole page on fake data. 48 tests
- 2026-12-16: weather *forecasts* as features (`hgb_v2`): ECMWF wind at 100 m + temperature from Open-Meteo's Previous Runs archive, 7 points, 310k rows (39 MB) since 2025-01-01. 70-day backtest: MAE 42.8 → 30.8, 3 h window regret 10.2 → 3.4. Issued 35.5 h ahead, like the daily 12:30 UTC run: 43.3 → 31.5. Archive checked first: error vs FMI measurements grows with lead time, so it holds real old forecasts. 57 tests
- 2026-12-16: P10–P90 band calibrated (conformal, last 56 days held out, margins scale with price level): coverage 56 % → 79 % in the 70-day test (78 % at the daily run's timing), average width 41 → 71 €/MWh, point forecast unchanged. 60 tests
- 2026-12-16: README rewritten for recruiters (results first, limits, lessons learned); MCP checked with a real stdio client; live dashboard loads without login; theme file added to the Docker image
- 2026-12-18: the pipeline now checks that tomorrow's prices arrived. The 10:30 UTC run was green without them, because they were not published yet. 70 tests

## Decisions
| Date | Decision | Why |
|---|---|---|
| 2026-12-07 | Store prices as EUR/MWh **excl. VAT**, UTC | Matches ENTSO-E; VAT/consumer price is a display concern |
| 2026-12-07 | ENTSO-E is source of truth; porssisahko never overwrites it | porssisahko is rounded, incl. VAT, short history |
| 2026-12-07 | Keep 15-min slots, don't resample to hourly in DB | Official resolution since 1 Oct 2025; resample in analysis if needed |
| 2026-12-13 | sahkotin.fi as keyless history source (priority between entsoe and porssisahko) | ENTSO-E token not here yet; sahkotin serves EUR/MWh excl. VAT with 15-min `quarter` mode back to 2015 |
| 2026-12-13 | scikit-learn HistGradientBoosting instead of LightGBM | Spec allows either; LightGBM on macOS needs libomp (brew), HistGB has no system deps and handles NaN features natively |
| 2026-12-13 | Backtest issue time = T-1 09:00 UTC; features only from prices ≤ T-1 and weather before issue | FR-18/21; enforced by `test_features_do_not_leak_…` |
| 2026-12-13 | Lags matched on Helsinki wall-clock slot, not UTC −24 h | DST weeks would otherwise shift the daily profile by an hour |
| 2026-12-13 | Add yesterday-naive as a second baseline | Seasonal-naive (7 d) alone is too easy to beat; report against the strongest naive |
| 2026-12-13 | Savings reported in € incl. VAT on the wholesale spread only | Transfer + tax are per kWh, so they cancel when shifting load |
| 2026-12-15 | Store hourly ENTSO-E prices (before 1 Oct 2025) as 4 × 15-min rows | Keeps one uniform 96-slot grid for lags, features and the dashboard; an hourly price applies to the whole hour anyway |
| 2026-12-15 | Don't feed Fingrid *actuals* to the model | Backtest got worse (45.3 vs 42.8 MAE): load/wind up to 09:00 the day before say little about tomorrow; forecasts should |
| 2026-12-13 | MCP SDK 2.x (`MCPServer`), tools raise SDK `ToolError` | 2.x renamed FastMCP; other exceptions are hidden from the agent as a generic error |
| 2026-12-16 | Dashboard answers "is it cheap now, and when should I use it?" instead of showing market data | Candles and session stats were hard to read and didn't serve the household problem in the README |
| 2026-12-16 | Chores only get sensible hours (sauna 16–23, laundry 7–22) | The cheapest slot is often ~03:00, useless advice for a sauna |
| 2026-12-16 | ECMWF via Open-Meteo, only 2–3 day old forecasts (`weather_lead`) | Must already exist at issue time. The shortest allowed lead is picked from the issue time; ICON-EU was equally good on validation (20.6 vs 20.5) |
| 2026-12-16 | Choose features on Jan–Oct 2026, run the 70-day test once | Picking features on the test period would flatter the result |
| 2026-12-16 | Train with the same issue offset as the live forecast | The daily run issues ~35 h ahead, not 15 h: it must not train on fresher weather than it will have |
| 2026-12-16 | New model version instead of overwriting `hgb_v1`; name lives in `queries.FORECAST_MODEL` | Old forecasts stay comparable; dashboard, MCP and model can't disagree |
| 2026-12-16 | Calibrate with a 56-day hold-out, margins relative to price level | Best interval score of 12 variants on Jan–Oct 2026 (79 % coverage there); 28 days reacted too much to single weeks. Costs a second fit per run |
| 2026-12-18 | Missing prices for tomorrow: warning before 12:30 UTC, red run after | An early run is harmless if a later one follows; after 12:30 UTC they have been out for 45+ min, so something is wrong |

## Open questions
- ~~Does porssisahko v1 give 15-min or hourly averages now?~~ v1 hourly, v2 15-min → switched to v2
- ~~Hosted Postgres: Neon vs Supabase free tier?~~ Neon (plain Postgres, no pausing of idle projects)
- ~~P10–P90 band only covers 56 % in backtest~~ calibrated: 79 % (2026-12-16). Still misses more above than below (14 % vs 7 %): price spikes
- ~~Weather *forecasts* as features~~ done: −28 % MAE (2026-12-16)
- Open-Meteo free tier is non-commercial only: fine for this project, not if it ever makes money

## Next steps
- [x] ENTSO-E API token → 1-year+ backfill done (2026-12-15)
- [x] `gh secret set ENTSOE_API_KEY` so the cron uses ENTSO-E too (2026-12-15)
- [x] Fingrid API key → 124/75 verified, backfilled (2026-12-15)
- [x] `docker compose up -d db` + first `--dry-run`, then real ingest
- [x] Push repo to GitHub, CI green (2026-12-15); repo is public as of 2026-12-16
- [x] Hosted Postgres (Neon), filled (2026-12-15)
- [x] GitHub secrets `DATABASE_URL`, `ENTSOE_API_KEY`, `FINGRID_API_KEY` → first cron run (2026-12-16)
- [x] 3 green cron days in a row (M2): every run 17–20 Dec was green (2026-12-20)
- [x] GitHub's own schedule ran up to 9 h late → cron-job.org now starts `ingest.yml` daily at 12:30 UTC through the API (workflow_dispatch, fine-grained token: Actions read/write on this repo only, expires 2027-09-29); the GitHub schedule stays as backup (2026-12-17)
- [x] Dashboard deployed to Streamlit Community Cloud → https://fi-electricity-price-qn5m2cmksjp4pzztrmyzdw.streamlit.app (2026-12-15; public, checked on a real phone 2026-12-17)
- [ ] Fingrid forecasts (165 consumption, 245 wind) as features — check what was known at T-1 09:00 (leakage!)
