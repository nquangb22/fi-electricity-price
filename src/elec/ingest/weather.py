"""FMI open data (no key): temperature + wind for a few stations -> weather_obs.

TODO (week 2): use the FMI WFS service (opendata.fmi.fi) or the `fmiopendata` package;
start with Helsinki-Vantaa + one coastal wind station. Cold = high demand, windy = cheap power.
"""


def fetch_observations(station: str, start: str, end: str):
    raise NotImplementedError
