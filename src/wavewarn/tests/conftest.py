import os

import pytest

# Route tests send many requests from one test client: no rate limits or keys
# there. test_access.py builds its own middleware with explicit settings.
os.environ["RATE_LIMIT_PER_MIN"] = "0"
os.environ["RATE_LIMIT_KEY_PER_MIN"] = "0"
os.environ.pop("API_KEY_REQUIRED", None)
os.environ.pop("WAVEWARN_API_KEYS", None)


@pytest.fixture(autouse=True)
def _no_forecast_log_in_tests(monkeypatch, request):
    """Route tests must not write to the real forecast log in the home folder."""
    monkeypatch.delenv("WAVEWARN_FORECAST_DB_URL", raising=False)
    if request.module.__name__.endswith("test_forecast_log"):
        return
    monkeypatch.setenv("WAVEWARN_FORECAST_LOG", "off")


@pytest.fixture(autouse=True)
def _no_real_normals_bundle(monkeypatch, request):
    """Tests use their own normals, not the bundled data/normals_bundle.json.gz."""
    if request.module.__name__.endswith("test_normals_bundle"):
        return
    from wavewarn.heatwave import climatology
    monkeypatch.setattr(climatology, "_bundle", {})


@pytest.fixture(autouse=True)
def _open_meteo_not_blocked():
    """Each test starts with Open-Meteo reachable (no back-off left over)."""
    from wavewarn.utils import openmeteo_gate
    openmeteo_gate.reset()
    yield
    openmeteo_gate.reset()
