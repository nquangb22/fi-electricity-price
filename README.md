# fi-electricity-price

> Finnish electricity spot price pipeline + next-day forecast dashboard, with an MCP server so AI agents can query the data.

**Status:** 🔨 building  ·  **Started:** 2026-11-30  ·  **Live demo:** _TODO_

## Problem
Finnish households on spot-price contracts pay a different price every 15 minutes. Most people don't know when tomorrow's cheap hours are or how much they'd save by shifting usage (sauna, EV charging, laundry).

## Questions it answers
- What are the **cheapest 3 hours tomorrow**?
- How good is my forecast vs. a naive baseline?
- How much could a typical household **save per month** by shifting flexible load?
- (via MCP) "Hey agent, when should I charge my car tonight?"

## Architecture
```
ENTSO-E / porssisahko.net ─┐
Fingrid (load, wind)       ├─► ingest (scheduled, GitHub Actions cron) ─► PostgreSQL
FMI (temperature, wind)    ─┘                                               │
                                     ┌──────────────────────────────────────┤
                                     ▼                  ▼                   ▼
                              forecast/ (baseline   analysis/ (cheapest   mcp_server/
                              → ML model)           window, savings)      (AI agent tools)
                                     └────────► dashboard/ (Streamlit, live link)
```

## Stack
- **Python 3.12**, pandas, SQLAlchemy, psycopg
- **PostgreSQL 16** (Docker locally; hosted free tier e.g. Neon/Supabase for the live version)
- **Forecast:** seasonal-naive baseline → gradient boosting (LightGBM / scikit-learn)
- **Dashboard:** Streamlit
- **MCP:** official `mcp` Python SDK
- **Quality:** pytest, ruff, GitHub Actions CI, Docker

## How to run
```bash
cp .env.example .env            # add API keys
docker compose up -d db         # start Postgres
python -m venv .venv && source .venv/bin/activate
pip install -e ".[dev]"
psql "$DATABASE_URL" -f src/elec/db/schema.sql
pytest                          # tests
python -m elec.ingest.prices    # pull prices
streamlit run dashboard/app.py  # dashboard
```

## Structure
```
src/elec/ingest/      API clients (prices, grid, weather)
src/elec/db/          schema.sql + DB helpers
src/elec/forecast/    baseline + model
src/elec/analysis/    cheapest window, savings calc
src/elec/mcp_server/  MCP tools over the data
dashboard/            Streamlit app
tests/                pytest
.github/workflows/    ci.yml (tests on push), ingest.yml (daily cron)
docs/                 plan, notes, decisions
```

## Results
_TODO: forecast MAE vs baseline, savings estimate, screenshot, live link._

## CV bullet
_Fill in when done, with real numbers:_
- Built an end-to-end Finnish electricity price pipeline (ENTSO-E, Fingrid, FMI → PostgreSQL, daily scheduled ingest) and a next-day forecast beating a seasonal-naive baseline by X% MAE; exposed the data to AI agents via an MCP server; tested and deployed with pytest, Docker and GitHub Actions.
