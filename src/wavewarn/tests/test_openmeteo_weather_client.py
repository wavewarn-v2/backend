"""Open-Meteo forecast client: one 10-day fetch per cell, retries, stale fallback."""

import httpx
import pytest

import wavewarn.utils.openmeteo_weather_client as om
from wavewarn.utils.cache import wx_cache


def _resp(status, payload=None):
    req = httpx.Request("GET", "https://api.open-meteo.com/v1/forecast")
    return httpx.Response(status, json=payload or {}, request=req)


def _full():
    n = 240
    return {"hourly": {"time": [f"t{i}" for i in range(n)], "temperature_2m": [30.0] * n}}


class _Client:
    calls = []
    script = []

    def __init__(self, *a, **k): pass
    def __enter__(self): return self
    def __exit__(self, *a): return False

    def get(self, url, params=None, headers=None):
        _Client.calls.append((url, dict(params or {})))
        return _Client.script.pop(0)


@pytest.fixture(autouse=True)
def _setup(monkeypatch):
    wx_cache._data.clear()
    om._last_good.clear()
    _Client.calls = []
    monkeypatch.setattr(om.httpx, "Client", _Client)
    monkeypatch.setattr(om.time, "sleep", lambda s: None)
    monkeypatch.delenv("OPEN_METEO_API_KEY", raising=False)


def test_one_fetch_serves_every_horizon():
    _Client.script = [_resp(200, _full())]
    assert len(om.fetch_weather_hourly(28.6, 77.2, days=3)["hourly"]["time"]) == 72
    assert len(om.fetch_weather_hourly(28.6, 77.2, days=10)["hourly"]["time"]) == 240
    assert len(_Client.calls) == 1
    assert _Client.calls[0][1]["forecast_days"] == 10
    assert "weather_code" in _Client.calls[0][1]["hourly"]


def test_server_errors_are_retried():
    _Client.script = [_resp(503), _resp(502), _resp(200, _full())]
    js = om.fetch_weather_hourly(28.6, 77.2, days=10)
    assert len(js["hourly"]["time"]) == 240
    assert len(_Client.calls) == 3


def test_rate_limit_backs_off_instead_of_retrying():
    from wavewarn.utils import openmeteo_gate
    _Client.script = [_resp(429), _resp(200, _full())]
    with pytest.raises(om.OMWeatherError):
        om.fetch_weather_hourly(28.6, 77.2, days=10)
    assert len(_Client.calls) == 1 and openmeteo_gate.blocked()


def test_stale_forecast_used_when_open_meteo_keeps_failing():
    _Client.script = [_resp(200, _full())]
    om.fetch_weather_hourly(28.6, 77.2)
    wx_cache._data.clear()  # pretend the hour-long cache expired
    _Client.script = [_resp(429)] * 3
    js = om.fetch_weather_hourly(28.6, 77.2, days=10)
    assert len(js["hourly"]["time"]) == 240
    assert "stale_since" in js


def test_error_raised_without_a_stale_copy():
    _Client.script = [_resp(429)] * 3
    with pytest.raises(om.OMWeatherError):
        om.fetch_weather_hourly(10.0, 10.0)


def test_client_errors_are_not_retried():
    _Client.script = [_resp(400)]
    with pytest.raises(om.OMWeatherError):
        om.fetch_weather_hourly(10.0, 10.0)
    assert len(_Client.calls) == 1


def test_api_key_uses_customer_host(monkeypatch):
    monkeypatch.setenv("OPEN_METEO_API_KEY", "k")
    _Client.script = [_resp(200, _full())]
    om.fetch_weather_hourly(28.6, 77.2)
    url, params = _Client.calls[0]
    assert url.startswith("https://customer-api.open-meteo.com") and params["apikey"] == "k"
