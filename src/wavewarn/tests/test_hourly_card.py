"""Per-hour data for the app's hourly card: weather type, UV, rain, AQI, tip."""

import datetime as dt

from fastapi.testclient import TestClient

import wavewarn.routes.risk as risk
from wavewarn.main import app
from wavewarn.routes.risk import hour_tip
from wavewarn.utils.weather_codes import condition_from_wmo, hour_condition, wmo_from_owm


def test_weather_codes():
    assert condition_from_wmo(0) == "clear"
    assert condition_from_wmo(3) == "cloudy"
    assert condition_from_wmo(63) == "rain"
    assert condition_from_wmo(95) == "thunderstorm"
    assert wmo_from_owm(800) == 0
    assert wmo_from_owm(211) == 95
    assert wmo_from_owm(721) == 45  # haze
    # no code -> guessed from cloud cover, and says so
    assert hour_condition(None, 90) == ("cloudy", "cloud_cover")
    assert hour_condition(2, 90) == ("partly_cloudy", "weather_code")
    assert hour_condition(None, None) == (None, None)


def test_hour_tip_uses_the_hours_numbers():
    t = hour_tip("high", temp=41, heat_index=45, rh=30, hour=14, is_day=1)
    assert "45°" in t and "Avoid the sun" in t
    assert "WBGT 32°" in hour_tip("high", temp=38, heat_index=44, wbgt=32.4, hour=13)
    assert "humid" in hour_tip("high", temp=36, heat_index=44, rh=70, hour=13)
    assert hour_tip("unknown") == "Heat data unavailable for this hour."
    assert "Good time to be outside" in hour_tip("safe", temp=24, hour=8, is_day=1)
    assert "cooler" in hour_tip("safe", temp=22, hour=23, is_day=0)


def test_hour_tip_adds_one_extra_note():
    assert "rain likely (80%)" in hour_tip("caution", temp=31, rain_pct=80, hour=15)
    assert "UV 10" in hour_tip("safe", temp=27, uv=10.2, is_day=1, hour=12)
    assert "UV" not in hour_tip("safe", temp=27, uv=10.2, is_day=0, hour=22)
    assert "hot dry wind" in hour_tip("high", temp=43, heat_index=44, wind=25, hour=15)
    assert "air is poor" in hour_tip("caution", temp=31, aqi_category="poor", hour=10)
    # only one extra note
    t = hour_tip("caution", temp=31, rain_pct=80, uv=11, aqi_category="poor", hour=12, is_day=1)
    assert "rain" in t and "UV" not in t and "air" not in t


def _fake_weather(lat, lon, days=5, **kw):
    start = dt.datetime.combine(dt.date.today(), dt.time())
    n = days * 24
    times = [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(n)]
    return {
        "provider": "openmeteo",
        "hourly": {
            "time": times,
            "temperature_2m": [38.0] * n,
            "relative_humidity_2m": [30] * n,
            "wind_speed_10m": [8.0] * n,
            "shortwave_radiation": [700.0] * n,
            "cloud_cover": [10] * n,
            "uv_index": [9.0] * n,
            "precipitation_probability": [10] * n,
            "weather_code": [1] * n,
            "is_day": [1] * n,
        },
    }


def _fake_aq(lat, lon, days=5):
    start = dt.datetime.combine(dt.date.today(), dt.time())
    n = days * 24
    return {"hourly": {
        "time": [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(n)],
        "pm2_5": [80.0] * n, "ozone": [60.0] * n}}


def test_forecast_hours_carry_card_fields(monkeypatch):
    monkeypatch.setattr(risk, "get_weather_hourly", _fake_weather)
    monkeypatch.setattr(risk, "fetch_air_quality", _fake_aq)
    r = TestClient(app).get("/risk/model/forecast",
                            params=dict(lat=28.61, lon=77.21, days=7, aqi_standard="naqi"))
    assert r.status_code == 200, r.text
    days = r.json()["days"]
    assert len(days) == 7
    h = days[0]["hourly"][12]
    w = h["weather"]
    assert w["uv_index"] == 9.0
    assert w["precipitation_probability_percent"] == 10
    assert w["condition"] == "mostly_clear" and w["condition_label"] == "Mostly clear"
    assert w["is_day"] is True
    assert h["air_quality"]["standard"] == "naqi" and h["air_quality"]["aqi"] > 0
    assert h["risk"]["insight"].endswith(".")
    # hourly AQI only covers the 5 days the air-quality forecast has
    assert days[6]["hourly"][12]["air_quality"] is None


def test_persona_changes_the_action():
    from wavewarn.heatwave.personas import get_persona
    w = hour_tip("high", persona=get_persona("outdoor_worker"), temp=41, heat_index=45, hour=14, is_day=1)
    assert w.startswith("Very hot, feels like 45°.") and "ORS" in w
    o = hour_tip("moderate", persona=get_persona("older_adult"), temp=36, heat_index=39, hour=15, is_day=1)
    assert "cool room" in o
    # hot night tip for older adults
    n = hour_tip("moderate", persona=get_persona("older_adult"), temp=33, heat_index=37, hour=23, is_day=0)
    assert "Hot night" in n
    # commuters get their tip only at commute hours
    c_rush = hour_tip("high", persona=get_persona("commuter"), temp=40, heat_index=44, hour=18, is_day=1)
    c_mid = hour_tip("high", persona=get_persona("commuter"), temp=40, heat_index=44, hour=14, is_day=1)
    assert "Travel later" in c_rush and "Travel later" not in c_mid
    # general keeps the default wording; safe hours unchanged for everyone
    g = hour_tip("high", persona=get_persona("general"), temp=41, heat_index=45, rh=30, hour=14)
    assert "Avoid the sun now" in g
    assert hour_tip("safe", persona=get_persona("student"), temp=24, hour=8, is_day=1).startswith("Comfortable")


def test_forecast_persona_param(monkeypatch):
    monkeypatch.setattr(risk, "get_weather_hourly", _fake_weather)
    monkeypatch.setattr(risk, "fetch_air_quality", _fake_aq)
    c = TestClient(app)
    r = c.get("/risk/model/forecast", params=dict(lat=28.61, lon=77.21, days=2, persona="student"))
    assert r.status_code == 200 and r.json()["persona"] == "student"
    assert c.get("/risk/model/forecast", params=dict(lat=28.61, lon=77.21, persona="pilot")).status_code == 422


def _fake_aq_dusty(lat, lon, days=5):
    js = _fake_aq(lat, lon, days)
    n = len(js["hourly"]["time"])
    js["hourly"]["pm2_5"] = [40.0] * n
    js["hourly"]["pm10"] = [300.0] * n
    js["hourly"]["nitrogen_dioxide"] = [30.0] * n
    return js


def test_forecast_reports_pm10_and_no2(monkeypatch):
    monkeypatch.setattr(risk, "get_weather_hourly", _fake_weather)
    monkeypatch.setattr(risk, "fetch_air_quality", _fake_aq_dusty)
    r = TestClient(app).get("/risk/model/forecast",
                            params=dict(lat=28.61, lon=77.21, days=7, aqi_standard="naqi"))
    assert r.status_code == 200, r.text
    days = r.json()["days"]
    aq = days[0]["daily"]["air_quality"]
    assert aq["pm10_ugm3"] == 300.0 and aq["no2_ugm3"] == 30.0
    assert aq["dominant"] == "pm10" and aq["category"] == "poor"
    assert days[0]["hourly"][12]["air_quality"]["dominant"] == "pm10"
    # days 6-7 are estimated and still carry PM10
    assert days[6]["daily"]["air_quality"]["pm10_ugm3"] < 300.0
