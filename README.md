# fi-electricity-price

> Finnish electricity spot price pipeline + next-day forecast dashboard, with an MCP server so AI agents can query the data.

**Status:** 🔨 building — live, updated daily  ·  **Started:** 2026-11-30  ·  **Live demo:** [fi-electricity-price-qn5m2cmksjp4pzztrmyzdw.streamlit.app](https://fi-electricity-price-qn5m2cmksjp4pzztrmyzdw.streamlit.app)

![Dashboard](docs/img/dashboard.png)

## Problem
Finnish households on spot-price contracts pay a different price every 15 minutes. Most people don't know when tomorrow's cheap hours are or how much they'd save by shifting usage (sauna, EV charging, laundry).

## Questions it answers
- What are the **cheapest 3 hours tomorrow**?
- How good is my forecast vs. a naive baseline?
- How much could a typical household **save per month** by shifting flexible load?
- (via MCP) "Hey agent, when should I charge my car tonight?"

## Results

Walk-forward backtest on ENTSO-E prices, **70 days** (8 Oct – 16 Dec 2026), forecasts issued at 09:00 UTC the day
before — i.e. *before* the day-ahead auction result is known. Retrained weekly, no shuffling.

| Model | MAE (€/MWh) | RMSE | 3 h window regret¹ |
|---|---:|---:|---:|
| **hgb_v2** (HistGradientBoosting + weather forecasts) | **30.8** | **57.1** | **3.4** |
| hgb_v1 (same model, past weather only) | 42.8 | 70.0 | 10.2 |
| Baseline: same slot yesterday | 58.3 | 92.5 | 15.5 |
| Baseline: same slot last week (seasonal-naive) | 69.8 | 102.9 | 14.9 |

→ **47 % lower MAE than the best naive baseline**, 56 % lower than seasonal-naive. Adding archived
ECMWF wind and temperature forecasts cut the error by 28 %.

The daily job usually forecasts earlier than this test, about 35 hours before the target day starts.
Tested that way, MAE is 31.5 (46 % better than the best baseline) and window regret is 5.5.

¹ *Window regret*: if you pick the cheapest 3 h window from the forecast, how much more you pay
(€/MWh) than if you'd known the real prices. That's the number a household actually feels.

Honest caveats:
- The P10–P90 band covers **79 %** of actual prices (target 80 %) after conformal calibration on the last 56 days;
  uncalibrated it was 56 %. It is weaker in volatile months: 86 % in October, about 75 % in November–December.
- Autumn 2026 prices were very volatile (0 → 400 €/MWh spikes) and spikes are still underestimated: in slots
  above 200 €/MWh the real average was 274, the forecast said 119.
- No peeking at the weather either: the model only uses forecasts that were already online when the price
  forecast is issued (2 or 3 days old, enforced by tests). Features were chosen on January–October 2026,
  before the 70-day test period.
- Fingrid consumption / wind *actuals* (as of the issue time) were tried as features and made MAE worse
  (45.3 vs 42.8), so they're stored but not used. Fingrid's own day-ahead forecasts are still untested.

**Savings:** running 10 kWh/day (≈ EV charging) in each day's cheapest 3 h window instead of at the
day-average price saved **≈ 15 €/month** (incl. VAT) over the last 30 days. Transfer fees and
electricity tax are per kWh, so they don't change when you only *move* consumption.

## Architecture
```
ENTSO-E / sahkotin.fi / porssisahko ─┐
Fingrid (load, wind; needs key)      ├─► elec.pipeline (daily, GitHub Actions cron) ─► PostgreSQL
FMI (temperature, wind)              ─┤                                               │
Open-Meteo (ECMWF forecasts)         ─┘                                               │
                                     ┌────────────────────────────────────────────────┤
                                     ▼                  ▼                             ▼
                              forecast/ (baseline   analysis/ (cheapest         mcp_server/
                              → HistGB + P10/P90)   window, savings)            (AI agent tools)
                                     └────────► dashboard/ (Streamlit)
```

Price sources, by priority — a lower one never overwrites a higher one:
`entsoe` (needs key, source of truth) > `sahkotin` (keyless, history) > `porssisahko` (keyless, last 2 days, fallback).

## Stack
- **Python 3.12+**, pandas, SQLAlchemy, psycopg
- **PostgreSQL 16** (Docker locally; hosted free tier e.g. Neon/Supabase for the live version)
- **Forecast:** seasonal-naive baseline → scikit-learn HistGradientBoosting (MAE + quantile loss)
- **Dashboard:** Streamlit + Plotly
- **MCP:** official `mcp` Python SDK (2.x)
- **Quality:** pytest (60 tests, incl. a feature-leakage test and a full dashboard run), ruff, GitHub Actions CI, Docker
- **Dev tools:** Docker Compose, GitHub Actions, Claude Code (AI coding assistant) — design decisions and their reasons are logged in [docs/notes.md](docs/notes.md)

## How to run
No API keys needed — without an ENTSO-E token prices come from sahkotin.fi (same values), and without a
Fingrid key the grid step is skipped.
```bash
cp .env.example .env                       # optional: ENTSOE_API_KEY, FINGRID_API_KEY
docker compose up -d db                    # Postgres 16, schema loaded on first start
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ml,dashboard,mcp]"
pytest                                     # tests (no network, no DB)

python -m elec.pipeline --backfill 2025-01-01     # ~2 years of prices + weather, then a forecast
python -m elec.forecast.model backtest --days 70  # walk-forward evaluation (~1.5 min)
streamlit run dashboard/app.py                    # http://localhost:8501
```
Daily afterwards: `python -m elec.pipeline` (that's what `.github/workflows/ingest.yml` runs at 12:30 UTC, with a backup run at 15:17 because GitHub can start scheduled jobs late).

### MCP server (Claude Desktop / Claude Code / any MCP client)
```json
{"mcpServers": {"fi-electricity": {
  "command": "/absolute/path/to/fi-electricity-price/.venv/bin/python",
  "args": ["-m", "elec.mcp_server.server"],
  "env": {"DATABASE_URL": "postgresql://elec:elec@localhost:5432/elec"}}}}
```
Tools (all read-only): `get_prices(day)`, `cheapest_hours(day, hours=3, contiguous=True)`,
`get_forecast(day)`, `estimate_savings(kwh_per_day, hours=3, days=30)`. `day` accepts
`YYYY-MM-DD`, `today`, `tomorrow`.

## Structure
```
src/elec/ingest/      prices (entsoe, sahkotin, porssisahko), weather (FMI), weather_forecast (Open-Meteo), grid (Fingrid), http retry
src/elec/db/          schema.sql, conn, queries (shared read helpers)
src/elec/forecast/    baseline.py, model.py (features, HistGB, walk-forward backtest)
src/elec/analysis/    cheapest window / slots, best time per chore, cheap/pricey levels, savings
src/elec/mcp_server/  MCP tools over the data
src/elec/pipeline.py  daily run: ingest all → forecast; non-zero exit if any step fails
dashboard/            Streamlit app
tests/                pytest + recorded fixtures
.github/workflows/    ci.yml (lint + tests + docker build), ingest.yml (daily cron)
docs/                 SPEC, plan, notes, decisions
```

## CV bullet
_Draft — update when live:_
- Built an end-to-end Finnish electricity price pipeline (ENTSO-E spot prices + FMI and ECMWF weather → PostgreSQL, daily scheduled ingest) and a next-day 15-min price forecast that beats the best naive baseline by 47 % MAE in a 70-day walk-forward backtest; exposed the data to AI agents via an MCP server; tested (incl. leakage tests) and deployed with pytest, Docker and GitHub Actions.
