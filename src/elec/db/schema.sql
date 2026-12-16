-- Timestamps are stored in UTC. Nordic day-ahead prices are 15-minute slots.

CREATE TABLE IF NOT EXISTS spot_price (
    ts_utc        TIMESTAMPTZ PRIMARY KEY,
    price_eur_mwh NUMERIC(10, 3) NOT NULL,
    source        TEXT NOT NULL,              -- 'entsoe' | 'porssisahko'
    fetched_at    TIMESTAMPTZ NOT NULL DEFAULT now()
);

CREATE TABLE IF NOT EXISTS grid_obs (
    ts_utc     TIMESTAMPTZ NOT NULL,
    metric     TEXT NOT NULL,                 -- e.g. 'consumption_mw', 'wind_mw'
    value      DOUBLE PRECISION NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ts_utc, metric)
);

CREATE TABLE IF NOT EXISTS weather_obs (
    ts_utc     TIMESTAMPTZ NOT NULL,
    station    TEXT NOT NULL,
    metric     TEXT NOT NULL,                 -- 'temp_c', 'wind_ms'
    value      DOUBLE PRECISION NOT NULL,
    PRIMARY KEY (ts_utc, station, metric)
);

-- Archived weather forecasts (Open-Meteo, ECMWF): value predicted lead_days * 24 h before ts_utc
CREATE TABLE IF NOT EXISTS weather_forecast (
    ts_utc     TIMESTAMPTZ NOT NULL,          -- valid time
    point      TEXT NOT NULL,
    metric     TEXT NOT NULL,                 -- 'wind_ms' (100 m), 'temp_c' (2 m)
    lead_days  SMALLINT NOT NULL,
    value      REAL NOT NULL,
    fetched_at TIMESTAMPTZ NOT NULL DEFAULT now(),
    PRIMARY KEY (ts_utc, point, metric, lead_days)
);

CREATE TABLE IF NOT EXISTS price_forecast (
    target_ts_utc TIMESTAMPTZ NOT NULL,
    model         TEXT NOT NULL,              -- 'seasonal_naive', 'hgb_v2', ...
    issued_at     TIMESTAMPTZ NOT NULL,
    price_eur_mwh NUMERIC(10, 3) NOT NULL,
    PRIMARY KEY (target_ts_utc, model, issued_at)
);
