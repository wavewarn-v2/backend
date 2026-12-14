# src/wavewarn/utils/data_status.py
"""
One vocabulary for "what kind of data is this value?".

Every response should say which of these applies, so users and developers can
never mistake an estimate for a measurement.

    observed      an actual measurement (e.g. a live station reading)
    forecast      a direct provider/model forecast
    derived       calculated by WaveWarn from observed or forecast inputs
    modelled      produced by a WaveWarn prediction model
    extrapolated  estimated beyond the source's real forecast horizon
    stale         data older than its allowed freshness
    missing       no usable data
"""
from typing import Iterable

OBSERVED = "observed"
FORECAST = "forecast"
DERIVED = "derived"
MODELLED = "modelled"
EXTRAPOLATED = "extrapolated"
STALE = "stale"
MISSING = "missing"

ALL_STATUSES = (OBSERVED, FORECAST, DERIVED, MODELLED, EXTRAPOLATED, STALE, MISSING)

# Higher = less certain.
_UNCERTAINTY_RANK = {
    OBSERVED: 0,
    DERIVED: 1,
    FORECAST: 2,
    MODELLED: 3,
    EXTRAPOLATED: 4,
    STALE: 5,
    MISSING: 6,
}


def weakest_status(*statuses: str) -> str:
    """
    The least certain status among the components that actually have data.
    Components that are `missing` are ignored (they are reported separately);
    if every component is missing the result is `missing`.
    """
    present: Iterable[str] = [s for s in statuses if s in _UNCERTAINTY_RANK and s != MISSING]
    present = list(present)
    if not present:
        return MISSING
    return max(present, key=lambda s: _UNCERTAINTY_RANK[s])
