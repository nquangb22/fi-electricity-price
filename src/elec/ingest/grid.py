"""Fingrid open data: consumption, wind production, etc. -> grid_obs.

TODO (week 2): pick dataset IDs on data.fingrid.fi (consumption, wind generation, forecasts),
call the datasets API with header `x-api-key: $FINGRID_API_KEY`, verify endpoint in their docs.
"""


def fetch_dataset(dataset_id: int, start: str, end: str):
    raise NotImplementedError
