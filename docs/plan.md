# Plan — ship before the Jan–Feb 2027 trainee pools

| Week | Focus | Done when |
|---|---|---|
| 1 (Dec 1–7) | Repo + Postgres + price ingest | `python -m elec.ingest.prices` fills `spot_price`; CI green; ENTSO-E + Fingrid keys requested |
| 2 (Dec 8–14) | Grid + weather ingest, backfill ~1 year from ENTSO-E | All 3 sources in DB, daily cron running against hosted Postgres |
| 3 (Dec 15–21) | Forecast: baseline → LightGBM (hour, weekday, temp, wind, load) | MAE vs seasonal-naive reported in README |
| 4 (Dec 22–Jan 4) | Dashboard + savings calc, deploy live (Streamlit Community Cloud) | Public link works on phone |
| 5 (Jan 5–11) | MCP server + polish README, screenshots, CV bullet with real numbers | Agent can answer "cheapest 3h tomorrow"; repo public |

Rule: something visible every week. Cut scope, not the deadline.
