import pytest


@pytest.fixture(autouse=True)
def _no_forecast_log_in_tests(monkeypatch, request):
    """Route tests must not write to the real forecast log in the home folder."""
    monkeypatch.delenv("WAVEWARN_FORECAST_DB_URL", raising=False)
    if request.module.__name__.endswith("test_forecast_log"):
        return
    monkeypatch.setenv("WAVEWARN_FORECAST_LOG", "off")
