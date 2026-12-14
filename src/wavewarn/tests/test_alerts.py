import datetime as dt
import math

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import wavewarn.routes.alerts as alerts_route  # noqa: E402
import wavewarn.routes.heatwave_analysis as hw  # noqa: E402
import wavewarn.routes.risk as risk  # noqa: E402
from wavewarn.heatwave import alert_engine, climatology  # noqa: E402
from wavewarn.heatwave.personas import PERSONAS, advice_for, get_persona  # noqa: E402
from wavewarn.main import app  # noqa: E402


def _weather(hot):
    def fake(lat, lon, days=5, **kw):
        start = dt.datetime.combine(dt.date.today(), dt.time())
        t, times = [], []
        for i in range(days * 24):
            h, d = i % 24, i // 24
            base = (30 + d * 0.8) if hot else 21
            amp = 13 if hot else 9
            t.append(round(base + amp * max(0, math.sin((h - 6) / 24 * 2 * math.pi)), 1))
            times.append((start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00"))
        n = len(t)
        return {"provider": "openmeteo", "elevation": 216.0, "timezone": "Asia/Kolkata",
                "utc_offset_seconds": 19800,
                "hourly": {"time": times, "temperature_2m": t,
                           "relative_humidity_2m": [35 if hot else 70] * n,
                           "wind_speed_10m": [6.0] * n,
                           "shortwave_radiation": [400.0 if 6 <= (i % 24) <= 18 else 0.0 for i in range(n)],
                           "cloud_cover": [10] * n, "apparent_temperature": t}}
    return fake


class _N:
    def __init__(self, hot):
        self.d = climatology.DayNormal(38.0 if hot else 30.0, 26.0 if hot else 19.0, 41.0, 400)
        self.source, self.base_period, self.latitude, self.longitude = "t", "1981-2010", 0, 0

    def for_date(self, _):
        return self.d


@pytest.fixture
def client_for(monkeypatch):
    def make(hot, aq_pm25=40.0):
        w = _weather(hot)
        for mod in (risk, hw, alerts_route):
            monkeypatch.setattr(mod, "get_weather_hourly", w)

        def fake_aq(lat, lon, days=5):
            start = dt.datetime.combine(dt.date.today(), dt.time())
            n = days * 24
            return {"hourly": {"time": [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00") for i in range(n)],
                               "pm2_5": [aq_pm25] * n, "ozone": [60.0] * n}}
        monkeypatch.setattr(risk, "fetch_air_quality", fake_aq)
        monkeypatch.setattr(hw, "get_cached_official_alerts_for_location", lambda **k: (None, False))
        monkeypatch.setattr(hw, "get_official_alerts_for_location",
                            lambda **k: (_ for _ in ()).throw(RuntimeError("offline")))
        monkeypatch.setattr(hw, "_schedule_official_refresh", lambda *a, **k: None)
        monkeypatch.setattr(hw.climatology, "get_normals", lambda lat, lon, **k: _N(hot))
        return TestClient(app)
    return make


def test_personas_listed(client_for):
    r = client_for(False).get("/alerts/personas")
    assert r.status_code == 200
    ids = [p["id"] for p in r.json()["personas"]]
    assert {"general", "outdoor_worker", "older_adult", "student", "commuter", "indoor"} <= set(ids)


def test_bad_persona_422(client_for):
    r = client_for(False).get("/alerts/check", params={"latitude": 28.6, "longitude": 77.2, "persona": "x"})
    assert r.status_code == 422


def test_hot_city_alerts(client_for):
    c = client_for(True)
    r = c.get("/alerts/check", params={"latitude": 28.61, "longitude": 77.21,
                                       "country_code": "IN", "persona": "outdoor_worker"})
    assert r.status_code == 200, r.text
    js = r.json()
    kinds = [a["kind"] for a in js["alerts"]]
    assert "heatwave" in kinds
    hw_alert = next(a for a in js["alerts"] if a["kind"] == "heatwave")
    assert hw_alert["id"].startswith("28.61,77.21|heatwave|")
    assert "shade" in hw_alert["body"]  # outdoor-worker advice
    assert js["today"]["level"] in ("yellow", "orange", "red")
    # ids are stable between calls
    again = c.get("/alerts/check", params={"latitude": 28.61, "longitude": 77.21,
                                           "country_code": "IN", "persona": "outdoor_worker"}).json()
    assert [a["id"] for a in again["alerts"]] == [a["id"] for a in js["alerts"]]


def test_mild_city_no_alerts(client_for):
    js = client_for(False).get("/alerts/check", params={
        "latitude": 12.97, "longitude": 77.59, "country_code": "IN", "persona": "older_adult"}).json()
    assert [a for a in js["alerts"] if a["kind"] in ("heatwave", "heat_stress")] == []
    assert js["today"]["level"] == "green"


def test_bad_air_alerts_sensitive_persona(client_for):
    js = client_for(False, aq_pm25=95.0).get("/alerts/check", params={
        "latitude": 12.97, "longitude": 77.59, "country_code": "IN", "persona": "older_adult"}).json()
    assert any(a["kind"] == "air_quality" for a in js["alerts"])


# --- engine unit tests -------------------------------------------------

def _day(date, level, tmax=44.0):
    return {"date": date, "max_temperature_c": tmax,
            "alert": {"level": level, "reason": f"{level} test"}}


def _fday(date, scores):
    return {"date": date, "hourly": [{"hour": h, "risk": {"score": s}} for h, s in enumerate(scores)],
            "daily": {"air_quality": {"tier": "good", "aqi": 30}}}


def test_persona_changes_heatwave_threshold():
    hwp = {"daily": [_day("2026-05-01", "yellow"), _day("2026-05-02", "yellow")]}
    fc = {"days": [_fday("2026-05-01", [10] * 24), _fday("2026-05-02", [10] * 24)]}
    kw = dict(heatwave=hwp, forecast=fc, latitude=1, longitude=2, today="2026-05-01")
    general = alert_engine.evaluate(persona=get_persona("general"), **kw)
    worker = alert_engine.evaluate(persona=get_persona("outdoor_worker"), **kw)
    assert general["alerts"] == []
    assert worker["alerts"][0]["kind"] == "heatwave"


def test_escalation_changes_id():
    fc = {"days": []}
    a = alert_engine.evaluate(persona=get_persona("general"), forecast=fc, latitude=1, longitude=2,
                              today="2026-05-01",
                              heatwave={"daily": [_day("2026-05-01", "orange")]})
    b = alert_engine.evaluate(persona=get_persona("general"), forecast=fc, latitude=1, longitude=2,
                              today="2026-05-01",
                              heatwave={"daily": [_day("2026-05-01", "red")]})
    assert a["alerts"][0]["id"] != b["alerts"][0]["id"]
    assert b["alerts"][0]["priority"] == "high"


def test_heat_stress_only_in_exposure_hours():
    scores = [10] * 24
    scores[22] = 95  # 10 PM: outside a commuter's hours
    fc = {"days": [_fday("2026-05-01", scores)]}
    out = alert_engine.evaluate(persona=get_persona("commuter"), forecast=fc, latitude=1, longitude=2,
                                today="2026-05-01", heatwave={"daily": [_day("2026-05-01", "green")]})
    assert out["alerts"] == []
    scores[9] = 70  # 9 AM: commute
    fc = {"days": [_fday("2026-05-01", scores)]}
    out = alert_engine.evaluate(persona=get_persona("commuter"), forecast=fc, latitude=1, longitude=2,
                                today="2026-05-01", heatwave={"daily": [_day("2026-05-01", "green")]})
    assert out["alerts"][0]["kind"] == "heat_stress"
    assert "9 AM" in out["alerts"][0]["body"]


def test_official_first():
    hwp = {"daily": [_day("2026-05-01", "red")],
           "official_warning": {"alerts": [{"identifier": "IMD-1", "severity": "Severe",
                                            "event": "Heat Wave", "headline": "Heat wave warning"}]}}
    out = alert_engine.evaluate(persona=get_persona("general"), heatwave=hwp, forecast={"days": []},
                                latitude=1, longitude=2, today="2026-05-01")
    assert out["alerts"][0]["kind"] == "official"


def test_every_persona_has_all_advice():
    for p in PERSONAS.values():
        for lv in ("green", "yellow", "orange", "red"):
            text = advice_for(p, lv, "IN")
            assert text and "{emergency}" not in text


def test_outlook_marks_days_for_this_persona():
    hwp = {"daily": [_day("2026-05-01", "green", 36.0), _day("2026-05-02", "yellow"),
                     _day("2026-05-03", "orange", 45.04)]}
    kw = dict(heatwave=hwp, forecast={"days": []}, latitude=1, longitude=2, today="2026-05-01")
    general = alert_engine.evaluate(persona=get_persona("general"), **kw)["outlook"]
    worker = alert_engine.evaluate(persona=get_persona("outdoor_worker"), **kw)["outlook"]
    assert [d["level"] for d in general] == ["green", "yellow", "orange"]
    assert [d["for_you"] for d in general] == [False, False, True]
    assert [d["for_you"] for d in worker] == [False, True, True]
    assert general[2]["max_temperature_c"] == 45.0


def test_exposure_hours_and_limit():
    scores = [10] * 24
    scores[9] = 65
    fc = {"days": [_fday("2026-05-01", scores)]}
    out = alert_engine.evaluate(persona=get_persona("commuter"), forecast=fc, latitude=1, longitude=2,
                                today="2026-05-01", heatwave={"daily": [_day("2026-05-01", "green")]})
    ex = out["exposure"]
    assert ex["label"] == "commute times" and ex["limit_score"] == 60
    assert [h["hour"] for h in ex["hours"]] == [8, 9, 10, 17, 18, 19, 20]
    nine = next(h for h in ex["hours"] if h["hour"] == 9)
    assert nine["above_limit"] and nine["tier"] == "high"
    assert not any(h["above_limit"] for h in ex["hours"] if h["hour"] != 9)


def test_personal_limit_alert_differs_by_person():
    def hour(h, t):
        return {"hour": h, "weather": {"temperature_c": t}, "risk": {"score": 10,
                "drivers": {"heat_index_c": t}}}
    temps = [28] * 24
    for h in range(11, 16):
        temps[h] = 36
    fc = {"days": [{"date": "2026-05-01", "hourly": [hour(h, t) for h, t in enumerate(temps)],
                    "daily": {"air_quality": {"tier": "good", "aqi": 30}}}]}
    kw = dict(persona=get_persona("general"), forecast=fc, latitude=1, longitude=2,
              today="2026-05-01", heatwave={"daily": [_day("2026-05-01", "green", 36)]})
    tough = alert_engine.evaluate(heat_limit_c=40, **kw)
    fragile = alert_engine.evaluate(heat_limit_c=33, **kw)
    assert tough["alerts"] == []
    a = fragile["alerts"][0]
    assert a["kind"] == "personal_heat" and "limit is 33°" in a["body"] and "11 AM to 4 PM" in a["body"]
