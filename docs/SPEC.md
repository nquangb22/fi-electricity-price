# fi-electricity-price — Specification

| | |
|---|---|
| **Version** | 0.2 |
| **Date** | 2026-12-16 |
| **Owner** | Quang |
| **Status** | Live: daily pipeline on GitHub Actions and Neon, public dashboard on Streamlit Community Cloud, MCP server over stdio |
| **Related** | [`plan.md`](plan.md) (timeline) · [`notes.md`](notes.md) (log, decisions) · [`../README.md`](../README.md) |

---

## 1. Purpose

Build an end-to-end data product that collects Finnish electricity market data, forecasts
next-day spot prices, and answers practical questions for households on spot-price contracts —
through a public dashboard and through an MCP server that AI agents can call.

It also has to work as a **portfolio piece** for 2027 summer trainee applications in data,
energy and industrial companies, so it must show: data engineering (ingest, storage,
scheduling), analytics/ML (forecast vs. baseline), product thinking (user questions, savings)
and engineering quality (tests, CI/CD, Docker).

## 2. Problem statement

Since 1 Oct 2025 the Nordic day-ahead market prices electricity in **15-minute slots** (96 a day).
Consumers on spot contracts can save money by moving flexible load (EV charging, sauna, laundry,
water heater) to cheap slots, but:

- tomorrow's prices are only published in the early afternoon, so planning further ahead means guessing;
- raw price tables don't answer "when should I run this?" or "is it worth the hassle?";
- the data is spread across several sources (prices, grid, weather) with different formats.

## 3. Users and use cases

| Persona | Needs |
|---|---|
| **Household on spot contract** | Cheapest window tomorrow; how much shifting saves per month |
| **AI agent / assistant** (via MCP) | Machine-readable prices, cheapest windows, forecasts |
| **Recruiter / interviewer** | Live demo, clear README, visible tests + CI, honest metrics |
| **Me (developer)** | Reliable daily pipeline that doesn't need babysitting |

### User stories

- **US-1** As a household, I want to see tomorrow's prices in local time, so I can plan my day.
- **US-2** As a household, I want the cheapest contiguous *N*-hour window for a given day, so I know when to charge the car.
- **US-3** As a household, I want an estimate of monthly savings from shifting *X* kWh/day, so I know if it's worth it.
- **US-4** As a household, I want a forecast for the day after tomorrow, with an honest accuracy number.
- **US-5** As an AI agent, I want to call tools like `cheapest_hours(day, hours)`, so I can answer the user's question.
- **US-6** As the developer, I want the pipeline to run daily on its own and fail loudly when it breaks.

## 4. Scope

### In scope (v1)
- Finland bidding zone only (`10YFI-1--------U`).
- Day-ahead spot prices, Fingrid consumption + wind, FMI temperature + wind, ECMWF weather forecasts (Open-Meteo).
- Next-day price forecast (one model + baseline).
- Streamlit dashboard, MCP server, daily scheduled ingest.

### Out of scope (v1)
- Other bidding zones, intraday / balancing markets.
- Retail contract margins, transfer fees (siirtomaksu), electricity tax — prices are wholesale only.
- User accounts, notifications, mobile app.
- Real-time control of devices.

## 5. Functional requirements

Priority: **M** = must (v1), **S** = should, **C** = could.

### 5.1 Ingest

| ID | Requirement | Pri | Status |
|---|---|---|---|
| FR-1 | Fetch FI day-ahead prices from ENTSO-E (A44) for any date range, chunked ≤ 1 year per request | M | ✅ backfilled since 2025-01-01 |
| FR-2 | Handle both PT15M and PT60M resolutions; when both exist for a slot, keep PT15M | M | ✅ (PT60M stored as 4 × 15-min) |
| FR-3 | Forward-fill points omitted by curveType A03 | M | ✅ code |
| FR-4 | Fetch latest prices from porssisahko.net without a key as fallback; convert c/kWh incl. VAT → EUR/MWh excl. VAT | M | ✅ v2 (15-min) |
| FR-5 | ENTSO-E data must never be overwritten by porssisahko data (generalised: entsoe > sahkotin > porssisahko) | M | ✅ |
| FR-6 | Validate before writing: no nulls, unique timestamps, prices within −600…+5000 EUR/MWh | M | ✅ code |
| FR-7 | Upserts are idempotent — re-running the same day changes nothing | M | ✅ code |
| FR-8 | Fetch Fingrid consumption and wind production (15-min) | M | ✅ datasets 124 + 75, backfilled |
| FR-9 | Fetch FMI temperature + wind for at least Helsinki-Vantaa and one coastal station | S | ✅ Helsinki-Vantaa + Kemi Ajos |
| FR-10 | Backfill at least 12 months of history for all sources | M | ✅ all sources since 2025-01-01 |
| FR-11 | CLI: `python -m elec.ingest.<source> [--start] [--end] [--dry-run]` | M | ✅ all + `elec.pipeline` |

### 5.2 Storage

| ID | Requirement | Pri |
|---|---|---|
| FR-12 | PostgreSQL 16; all timestamps `TIMESTAMPTZ` in **UTC**, slot start time | M |
| FR-13 | Prices stored as **EUR/MWh excl. VAT**; consumer price (c/kWh incl. VAT) computed only for display | M |
| FR-14 | Every row records `source` and `fetched_at` | M |
| FR-15 | Forecasts stored with `model` and `issued_at`, so past forecasts can be evaluated honestly | M |

### 5.3 Forecast

| ID | Requirement | Pri |
|---|---|---|
| FR-16 | Baseline: seasonal-naive (same slot, 7 days earlier) | M |
| FR-17 | Model: gradient boosting (LightGBM or scikit-learn HistGB) with calendar, lagged price, temperature, wind, consumption features | M |
| FR-18 | Horizon: all 96 slots of D+1, issued before ~11:00 CET on day D (i.e. *before* the official prices are known) | M |
| FR-19 | Evaluation: walk-forward / time-based split only — no random shuffling | M |
| FR-20 | Report MAE and RMSE (EUR/MWh) vs. baseline on a held-out period of ≥ 8 weeks | M |
| FR-21 | Only use features that would have been available at issue time (no leakage) | M |
| FR-22 | Prediction intervals (e.g. quantile regression P10/P90) | C |

### 5.4 Analysis

| ID | Requirement | Pri | Status |
|---|---|---|---|
| FR-23 | `cheapest_window(prices, hours)` — cheapest *contiguous* window, works for 15/60-min slots | M | ✅ |
| FR-24 | `shift_savings(prices, kwh, hours)` — saving vs. day average | M | ✅ |
| FR-25 | Monthly savings estimate for a configurable load profile (e.g. EV 10 kWh/day) | S | ✅ |
| FR-26 | Cheapest *non-contiguous* N slots (for loads that can pause) | C | ✅ |

### 5.5 Dashboard

| ID | Requirement | Pri |
|---|---|---|
| FR-27 | Price chart for today + tomorrow, in Europe/Helsinki time, toggle EUR/MWh ↔ c/kWh incl. VAT | M |
| FR-28 | Highlight cheapest 3 h window (hours selectable 1–6) | M |
| FR-29 | Forecast vs. actual chart for the last 14 days + MAE vs. baseline | M |
| FR-30 | Savings calculator (kWh/day slider → €/month) | S |
| FR-31 | "Data last updated" timestamp; clear message when tomorrow's prices aren't out yet | M |
| FR-32 | Public URL, loads in < 5 s on a phone | M |

### 5.6 MCP server

| ID | Tool | Input | Output | Pri |
|---|---|---|---|---|
| FR-33 | `get_prices` | `day: YYYY-MM-DD` (Helsinki) | list of `{ts, price_eur_mwh}` | M |
| FR-34 | `cheapest_hours` | `day`, `hours=3` | `{start, end, avg_price}` | M |
| FR-35 | `get_forecast` | `day` | list of `{ts, forecast_eur_mwh, model}` | S |
| FR-36 | `estimate_savings` | `kwh_per_day`, `hours`, `days=30` | `{eur_per_month}` | C |

All tools are **read-only**. Errors return a readable message (e.g. "prices for 2026-12-15 not published yet").

## 6. Non-functional requirements

| ID | Requirement |
|---|---|
| NFR-1 | **Reliability:** daily ingest succeeds ≥ 95 % of days over a month; failures show up as a red GitHub Actions run |
| NFR-2 | **Freshness:** tomorrow's prices in the DB within 2 h of publication |
| NFR-3 | **Quality:** `pytest` + `ruff` pass on every push; core logic (parsers, analysis, baseline) ≥ 80 % line coverage |
| NFR-4 | **Reproducibility:** `docker compose up` + one command gives a working local setup |
| NFR-5 | **Security:** no secrets in git; keys only in `.env` locally and GitHub Secrets in CI |
| NFR-6 | **Cost:** €0/month — free tiers only (GitHub Actions, Neon/Supabase, Streamlit Community Cloud) |
| NFR-7 | **Time zones:** store UTC, display Europe/Helsinki; DST days (92 / 100 slots) handled correctly |
| NFR-8 | **API etiquette:** respect rate limits, one scheduled run per day, retries with backoff |
| NFR-9 | **Docs:** README explains problem, architecture, how to run, results, in < 5 min reading |

## 7. Data sources

| Source | Data | Resolution | Auth | Notes |
|---|---|---|---|---|
| ENTSO-E Transparency (`web-api.tp.entsoe.eu/api`) | Day-ahead prices, A44 | PT15M (PT60M before 1 Oct 2025) | Token via email to ENTSO-E | XML; source of truth |
| porssisahko.net | Latest prices | v2: 15 min, v1: hourly | None | c/kWh incl. VAT; short history; last-resort fallback |
| sahkotin.fi | Day-ahead prices, history since 2015 | 15 min with `quarter` (pre-Oct-2025 hours repeated ×4) | None | EUR/MWh excl. VAT; keyless backfill until ENTSO-E token arrives |
| Fingrid (`data.fingrid.fi`) | Consumption, wind generation (+ forecasts) | 15 min / 3 min | Free API key | Dataset IDs to pick in week 2 |
| FMI open data (`opendata.fmi.fi`) | Temperature, wind speed | 10 min | None | WFS / `fmiopendata` package |

Unit conversions: `1 c/kWh = 10 EUR/MWh`. Finnish VAT on electricity = **25.5 %** (since 1 Sep 2024).

## 8. Data model

```
spot_price      (ts_utc PK, price_eur_mwh, source, fetched_at)
grid_obs        (ts_utc, metric, value, fetched_at)            PK (ts_utc, metric)
weather_obs     (ts_utc, station, metric, value)               PK (ts_utc, station, metric)
price_forecast  (target_ts_utc, model, issued_at, price_eur_mwh)  PK (target_ts_utc, model, issued_at)
```

Long/narrow format for `grid_obs` and `weather_obs`, so adding a metric needs no migration.
Full DDL: [`src/elec/db/schema.sql`](../src/elec/db/schema.sql).

## 9. Architecture

```
          ┌──────────── GitHub Actions cron (daily, ~12:30 UTC) ────────────┐
          │                                                                  │
 ENTSO-E ─┤                                                                  │
 porssisahko ─► elec.ingest.* ──validate──► PostgreSQL ◄── elec.forecast ──► price_forecast
 Fingrid ─┤                                    │
 FMI ─────┘                                    │
                     ┌─────────────────────────┼──────────────────────┐
                     ▼                         ▼                      ▼
              elec.analysis            dashboard/app.py        elec.mcp_server
              (cheapest, savings)      (Streamlit, public)     (AI agent tools)
```

### Repo layout

```
src/elec/ingest/      entsoe.py, prices.py, grid.py, weather.py
src/elec/db/          schema.sql, conn.py
src/elec/forecast/    baseline.py, model.py (week 3)
src/elec/analysis/    cheapest.py
src/elec/mcp_server/  server.py
dashboard/            app.py
tests/                unit tests + fixtures/ (recorded API samples)
.github/workflows/    ci.yml, ingest.yml
docs/                 SPEC.md, plan.md, notes.md
```

### Tech stack

Python 3.12 · pandas · SQLAlchemy + psycopg · PostgreSQL 16 · LightGBM / scikit-learn ·
Streamlit + Plotly · `mcp` Python SDK · pytest · ruff · Docker · GitHub Actions.

## 10. Testing strategy

| Level | What | Where |
|---|---|---|
| Unit | Parsers against **recorded fixtures** (no network in tests), analysis functions, baseline | `tests/` — runs in CI |
| Integration | Ingest → real Postgres in Docker, idempotent upsert | CI service container (week 2) |
| Data checks | `validate()` before every write; row counts per day (expect 92/96/100) | in pipeline |
| Model | Walk-forward backtest, MAE vs. baseline must improve, or the baseline ships | notebook + `forecast` module |
| Smoke | Dashboard starts; MCP tools respond with a seeded DB | CI (week 4–5) |

## 11. Deployment

| Piece | Where | Trigger |
|---|---|---|
| Database | Neon or Supabase free Postgres | — |
| Ingest + forecast | GitHub Actions `ingest.yml` | cron daily + manual |
| CI | GitHub Actions `ci.yml` | every push / PR |
| Dashboard | Streamlit Community Cloud | push to `main` |
| MCP server | Local (stdio) — run from Claude Desktop / any MCP client | manual |

## 12. Milestones & acceptance criteria

| # | Milestone | Week | Done when |
|---|---|---|---|
| M1 | Price ingest live | Dec 7–13 | `--dry-run` works on real data, 1-year ENTSO-E backfill in local DB, CI green on GitHub |
| M2 | All sources + cron | Dec 14–20 | Fingrid + FMI in DB; hosted Postgres filled daily by cron for 3 days in a row |
| M3 | Forecast | Dec 21–Jan 3 | Backtest table in README: model MAE vs. seasonal-naive on ≥ 8 weeks |
| M4 | Dashboard live | Jan 4–10 | Public URL; FR-27…FR-31 work on phone |
| M5 | MCP + polish | Jan 11–17 | An agent answers "cheapest 3 h tomorrow" via MCP; README has screenshots + CV bullet with real numbers; repo public |

**Definition of done (whole project):** a stranger can open the README, see the live link and the
metric, clone the repo and run it locally in under 10 minutes.

## 13. Risks

| Risk | Impact | Mitigation |
|---|---|---|
| ENTSO-E token takes days to arrive | Blocks backfill | Build on porssisahko first; request token early |
| API formats change (e.g. 15-min transition) | Silent bad data | Strict validation, fixture tests, fail loudly |
| Model doesn't beat baseline | Weak story | Ship baseline + honest numbers; explain why prices are hard (wind, nuclear outages) |
| Data leakage in features | Fake-good metrics | FR-21, time-based splits, features stamped with availability time |
| Free tier limits / cold starts | Slow demo | Keep DB small (only needed history), cache in Streamlit |
| Exam season / applications eat time | Plan slips | Cut order in `plan.md`: FMI → LightGBM → savings calculator |

## 14. Open questions

> **Update 2026-12-15:** ENTSO-E token received; backfill done, all stored prices are now `entsoe`. Q2 answered: Neon (eu-central-1). Q3 answered: actuals 124 (consumption, 15 min) + 75 (wind, 15 min); forecasts 165 (consumption, daily) / 245 (wind, every 15 min) are candidates for model features.
>
> **Update 2026-12-13:** Q1 answered — porssisahko v1 = hourly averages, v2 = 15-min (now default). Q4 answered — both, with a toggle (dashboard default c/kWh incl. VAT). Q3 has a proposal (124 consumption, 75 wind) to verify once the key arrives.

1. Does porssisahko v1 return 15-min or hourly averages now? → check on first real run.
2. Neon vs. Supabase for hosted Postgres?
3. Which Fingrid dataset IDs (consumption actual vs. forecast, wind actual vs. forecast)?
4. Forecast in EUR/MWh only, or also show consumer c/kWh incl. VAT on the dashboard? (leaning: both, toggle)

## 15. Glossary

| Term | Meaning |
|---|---|
| Day-ahead / spot price | Price set in the daily auction for each slot of the next day |
| MTU | Market Time Unit — the slot length; 15 min since 1 Oct 2025 |
| A44 | ENTSO-E document type for day-ahead prices |
| curveType A03 | Points omitted when the value doesn't change from the previous one |
| Bidding zone | Price area; Finland is one zone (`10YFI-1--------U`) |
| Seasonal-naive | Forecast = value at the same time one season (here: one week) ago |
| MAE | Mean absolute error — average size of the forecast miss, in EUR/MWh |
| MCP | Model Context Protocol — standard way for AI agents to call tools/data |
