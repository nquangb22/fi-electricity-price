# Finnish electricity price forecast

Finnish households on spot-price contracts pay a different price every 15 minutes, and tomorrow's
prices are only published in the early afternoon. This project collects the market data every day,
forecasts prices before they are published, and tells you when to charge the car or heat the sauna.

**[Open the live dashboard](https://fi-electricity-price-qn5m2cmksjp4pzztrmyzdw.streamlit.app)** · built by one
person, running daily on free tiers

![Dashboard showing the current price, the cheapest hours and a schedule for household appliances](docs/img/dashboard.png)

## Results

- **The forecast error is 47 % lower** than the best simple baseline (repeating yesterday's prices).
- **Picking the cheapest 3 hours from the forecast** costs only 3.4 €/MWh (about 0.4 c/kWh) more than
  picking them with perfect knowledge.
- **Moving 10 kWh a day**, roughly one EV charge, to each day's cheapest 3 hours would have saved about
  **16 € a month** (17 Nov – 16 Dec 2026, incl. VAT).

| Model | MAE (€/MWh) | RMSE | Extra cost of its cheapest 3 h (€/MWh) |
|---|---:|---:|---:|
| **Gradient boosting + weather forecasts** (`hgb_v2`) | **30.8** | **57.1** | **3.4** |
| Gradient boosting, past weather only (`hgb_v1`) | 42.8 | 70.0 | 10.2 |
| Baseline: same time yesterday | 58.3 | 92.5 | 15.5 |
| Baseline: same time last week | 69.8 | 102.9 | 14.9 |

Walk-forward backtest over 70 days (8 Oct – 16 Dec 2026), retrained weekly, each forecast issued at
09:00 UTC the day before, when the official prices are not known yet.

### How I kept the numbers honest

- **No data from the future.** The model only uses weather forecasts that were already online when the price
  forecast is made, so they are 2–3 days old. Tests fail if a feature can see anything later.
- **Features were chosen on January–October 2026**, before the 70-day test period.
- **Tested the way it really runs.** The daily job forecasts about 35 hours ahead, earlier than the
  table assumes. At that timing the MAE is 31.5, still 46 % better than the best baseline.

### Known limits

- **Price spikes are underestimated.** In slots above 200 €/MWh, the real average was 274 and the forecast 119.
- **The P10–P90 range covers 79 % of real prices** (target 80 %), after conformal calibration raised it from
  56 %. It covers less in volatile months: 86 % in October, about 75 % in November and December.
- **Savings are the energy part of the bill only.** Transfer fees and electricity tax are charged per kWh, so
  they don't change when you move consumption.

## How it works

```mermaid
flowchart LR
    A[ENTSO-E<br>spot prices] --> P
    B[FMI<br>measured weather] --> P
    C[Open-Meteo<br>ECMWF forecasts] --> P
    D[Fingrid<br>load and wind] --> P
    P[Daily pipeline<br>GitHub Actions] --> DB[(PostgreSQL<br>Neon)]
    DB --> F[Forecast<br>scikit-learn]
    F --> DB
    DB --> W[Dashboard<br>Streamlit]
    DB --> M[MCP server<br>for AI agents]
```

- **Pipeline:** each source is a separate step. If one fails, the others still run and the job turns red.
  Re-running is always safe. The job also turns red if tomorrow's prices are still missing after 12:30 UTC.
- **Prices:** ENTSO-E is the source of truth. If it is down, sahkotin.fi and then porssisahko.net fill in, and
  a backup source never overwrites a better one.
- **Time:** everything is stored in UTC and shown in Finnish time. Days with 23 or 25 hours are handled and tested.
- **Fingrid data** is collected but not used by the model: yesterday's load and wind made the forecast worse.

## What I learned

- **Better data beat a better model.** Adding weather forecasts cut the error by 28 % with the same algorithm.
- **A strong baseline matters.** Against last week's prices the improvement looks like 56 %; against the
  stronger baseline, yesterday's prices, it is 47 %. I report the second.
- **A model's own uncertainty can't be trusted blindly.** Its "80 %" range held only 56 % of real prices until
  it was calibrated on held-out weeks.

More decisions and their reasons are logged in [docs/notes.md](docs/notes.md).

## Ask it from an AI assistant

The MCP server lets Claude or another MCP client query the data, for example "When should I charge my car
tonight?". It has four read-only tools: `get_prices`, `cheapest_hours`, `get_forecast` and `estimate_savings`.

```json
{"mcpServers": {"fi-electricity": {
  "command": "/absolute/path/to/fi-electricity-price/.venv/bin/python",
  "args": ["-m", "elec.mcp_server.server"],
  "env": {"DATABASE_URL": "postgresql://elec:elec@localhost:5432/elec"}}}}
```

## Run it yourself

You need Python 3.12 and Docker. No API keys are required: without them, prices come from sahkotin.fi and the
Fingrid step is skipped.

```bash
cp .env.example .env
docker compose up -d db
python3 -m venv .venv && source .venv/bin/activate
pip install -e ".[dev,ml,dashboard,mcp]"

python -m elec.pipeline --backfill 2025-01-01     # load history, then make a forecast
streamlit run dashboard/app.py                    # http://localhost:8501

pytest                                            # 70 tests, no network or database needed
python -m elec.forecast.model backtest --days 70  # reproduce the evaluation (about 4 minutes)
```

After that, `python -m elec.pipeline` is the daily run. On GitHub it is scheduled at 12:30 UTC, with a backup
at 15:17 because scheduled jobs can start late.

## Stack and structure

Python, pandas, SQLAlchemy, PostgreSQL, scikit-learn, Streamlit, Plotly, MCP Python SDK, pytest, ruff, Docker and
GitHub Actions. I used Claude Code as an AI coding assistant.

| Folder | Contents |
|---|---|
| `src/elec/ingest/` | One module per data source, with retries and validation |
| `src/elec/forecast/` | Baselines, features, model, calibration and backtest |
| `src/elec/analysis/` | Cheapest windows, price levels and savings |
| `src/elec/mcp_server/` | Tools for AI agents |
| `src/elec/db/` | Schema and shared queries |
| `dashboard/` | Streamlit app |
| `docs/` | [Specification](docs/SPEC.md), [plan](docs/plan.md) and [decision log](docs/notes.md) |

## Data sources

[ENTSO-E Transparency Platform](https://transparency.entsoe.eu/), [FMI open data](https://en.ilmatieteenlaitos.fi/open-data),
[Open-Meteo](https://open-meteo.com/) (CC BY 4.0, non-commercial use), [Fingrid open data](https://data.fingrid.fi/),
[sahkotin.fi](https://sahkotin.fi/) and [porssisahko.net](https://porssisahko.net/).
