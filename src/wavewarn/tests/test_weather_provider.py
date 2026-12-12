import pytest

from wavewarn.utils import weather_provider as wp
from wavewarn.utils import settings as settings_mod
from wavewarn.utils.settings import CFG, update_config


def _fake_om(calls):
    def f(lat, lon, days=5):
        calls.append("om")
        return {"hourly": {"time": ["t"]}, "utc_offset_seconds": 0}
    return f


def _fake_owm(calls):
    def f(lat, lon, days=2, hours=None):
        calls.append("owm")
        return {"hourly": {"time": ["t"]}, "utc_offset_seconds": 19800}
    return f


def _fail_metno(lat, lon, days=5):
    raise RuntimeError("metno down")


@pytest.fixture(autouse=True)
def _no_live_metno(monkeypatch):
    monkeypatch.setattr(wp, "metno_fetch", _fail_metno)


def test_auto_uses_metno_before_openweather(monkeypatch):
    calls = []

    def boom(lat, lon, days=5):
        calls.append("om")
        raise RuntimeError("HTTP 429")

    def metno(lat, lon, days=5):
        calls.append("metno")
        return {"hourly": {"time": ["t"] * 240}, "utc_offset_seconds": 19800}

    monkeypatch.setattr(wp, "om_fetch", boom)
    monkeypatch.setattr(wp, "metno_fetch", metno)
    monkeypatch.setattr(wp, "owm_fetch", _fake_owm(calls))
    out = wp.get_weather_hourly(1, 2, provider="auto", days=10)
    assert calls == ["om", "metno"]
    assert out["provider"] == "metno" and "429" in out["fallback_reason"]


def test_openmeteo_only_does_not_touch_openweather(monkeypatch):
    calls = []
    monkeypatch.setattr(wp, "om_fetch", _fake_om(calls))
    monkeypatch.setattr(wp, "owm_fetch", _fake_owm(calls))
    out = wp.get_weather_hourly(1, 2, provider="openmeteo")
    assert out["provider"] == "openmeteo" and calls == ["om"]


def test_auto_falls_back_and_says_why(monkeypatch):
    calls = []

    def boom(lat, lon, days=5):
        calls.append("om")
        raise RuntimeError("boom")

    monkeypatch.setattr(wp, "om_fetch", boom)
    monkeypatch.setattr(wp, "owm_fetch", _fake_owm(calls))
    out = wp.get_weather_hourly(1, 2, provider="auto")
    assert calls == ["om", "owm"]
    assert out["provider"] == "openweather"
    assert out["fallback_from"] == "openmeteo"
    assert "boom" in out["fallback_reason"] and "metno down" in out["fallback_reason"]


def test_auto_when_both_fail_reports_both(monkeypatch):
    def fail_om(lat, lon, days=5):
        raise RuntimeError("om down")

    def fail_owm(lat, lon, days=2, hours=None):
        raise RuntimeError("owm down")

    monkeypatch.setattr(wp, "om_fetch", fail_om)
    monkeypatch.setattr(wp, "owm_fetch", fail_owm)
    with pytest.raises(wp.WeatherProviderError) as exc:
        wp.get_weather_hourly(1, 2, provider="auto")
    assert "om down" in str(exc.value) and "owm down" in str(exc.value)


def test_default_follows_the_server_setting(monkeypatch):
    calls = []
    monkeypatch.setattr(wp, "om_fetch", _fake_om(calls))
    monkeypatch.setattr(wp, "owm_fetch", _fake_owm(calls))
    monkeypatch.setattr(CFG, "weather_provider_prefer", "openweather")
    out = wp.get_weather_hourly(1, 2)                # no provider given
    assert out["provider"] == "openweather" and calls == ["owm"]


def test_prefer_beats_provider(monkeypatch):
    calls = []
    monkeypatch.setattr(wp, "om_fetch", _fake_om(calls))
    monkeypatch.setattr(wp, "owm_fetch", _fake_owm(calls))
    out = wp.get_weather_hourly(1, 2, provider="openmeteo", prefer="openweather")
    assert out["provider"] == "openweather"


def test_unknown_provider_is_rejected(monkeypatch):
    with pytest.raises(wp.WeatherProviderError):
        wp.get_weather_hourly(1, 2, provider="nope")


def test_env_value_with_stray_space_or_case_is_cleaned(monkeypatch):
    monkeypatch.setenv("WEATHER_PROVIDER_PREFER", " AUTO ")
    assert settings_mod._provider_from_env() == "auto"
    monkeypatch.setenv("WEATHER_PROVIDER_PREFER", "OpenMeteo")
    assert settings_mod._provider_from_env() == "openmeteo"


def test_invalid_env_value_falls_back_to_auto(monkeypatch):
    monkeypatch.setenv("WEATHER_PROVIDER_PREFER", "banana")
    assert settings_mod._provider_from_env() == "auto"


def test_admin_config_rejects_invalid_provider():
    with pytest.raises(ValueError):
        update_config({"weather_provider_prefer": "banana"})
