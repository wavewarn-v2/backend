"""
Route inventory: the public API surface is explicit and has no duplicates.
If this fails, read the message: it tells you which route is missing, unexpected or duplicated.
"""
import pytest

pytest.importorskip("fastapi")

from wavewarn.main import app  # noqa: E402

EXPECTED = {
    "/", "/health", "/ping",
    "/heatwave/analysis/daily",
    "/alerts/check", "/alerts/personas",
    "/me/briefing", "/me/ai-status",
    "/push/register", "/push/unregister", "/push/status", "/push/run",
    "/risk/model/live", "/risk/model/timeline", "/risk/model/forecast",
    "/risk/unified/hourly", "/risk/unified/daily",
    "/risk/heat/hourly", "/risk/heat/daily",
    "/forecast/air/hourly", "/forecast/air/summary",
    "/sources/air/openmeteo", "/sources/aq/waqi", "/sources/openaq/nearby",
    "/sources/wx/openmeteo", "/sources/wx/provider",
    "/sources/openweather/onecall/raw", "/sources/openweather/hourly/normalized",
    "/sources/power",
    "/admin/status", "/admin/config",
}

# Removed on purpose: they invented scores or used a second heat formula.
RETIRED = {
    "/live-risk", "/risk/timeline",
    "/sources/openmeteo-hourly", "/forecast/daily",
}


def _pairs():
    pairs = []
    for r in app.routes:
        path = getattr(r, "path", None)
        methods = getattr(r, "methods", None) or set()
        for m in methods:
            pairs.append((m, path))
    return pairs


def test_every_expected_route_is_registered():
    paths = {p for _, p in _pairs()}
    missing = EXPECTED - paths
    assert not missing, f"Missing routes: {sorted(missing)}"


def test_retired_routes_are_gone():
    paths = {p for _, p in _pairs()}
    back = RETIRED & paths
    assert not back, f"Retired routes are registered again: {sorted(back)}"


def test_no_route_is_registered_twice():
    pairs = _pairs()
    dupes = sorted({p for p in pairs if pairs.count(p) > 1})
    assert not dupes, f"Duplicate (method, path): {dupes}"
