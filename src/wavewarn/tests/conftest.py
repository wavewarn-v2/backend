import pytest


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
