import datetime as dt
import math

import pytest

pytest.importorskip("fastapi")
from fastapi.testclient import TestClient  # noqa: E402

import wavewarn.routes.alerts as alerts_route  # noqa: E402
import wavewarn.routes.heatwave_analysis as hw  # noqa: E402
import wavewarn.routes.risk as risk  # noqa: E402
from wavewarn.heatwave import briefing, climatology  # noqa: E402
from wavewarn.main import app  # noqa: E402
from wavewarn.utils import ai_text  # noqa: E402

CLIMATES = {
    # base, amplitude, humidity, normal max, normal min
    "hot": (31.0, 13.0, 35, 38.0, 26.0),
    "mild": (21.0, 8.0, 60, 30.0, 19.0),
    "cold": (1.0, 6.0, 70, 16.0, 8.0),
}


def _weather(kind):
    base, amp, rh, *_ = CLIMATES[kind]

    def fake(lat, lon, days=5, **kw):
        start = dt.datetime.combine(dt.date.today(), dt.time())
        t, times = [], []
        for i in range(days * 24):
            h = i % 24
            t.append(round(base + amp * max(0, math.sin((h - 6) / 24 * 2 * math.pi)), 1))
            times.append((start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00"))
        n = len(t)
        return {"provider": "openmeteo", "elevation": 216.0, "timezone": "Asia/Kolkata",
                "utc_offset_seconds": 19800,
                "hourly": {"time": times, "temperature_2m": t,
                           "relative_humidity_2m": [rh] * n,
                           "wind_speed_10m": [6.0] * n,
                           "shortwave_radiation": [400.0 if 6 <= (i % 24) <= 18 else 0.0 for i in range(n)],
                           "cloud_cover": [10] * n, "apparent_temperature": t}}
    return fake


class _N:
    def __init__(self, kind):
        _, _, _, nmax, nmin = CLIMATES[kind]
        self.d = climatology.DayNormal(nmax, nmin, 41.0, 400)
        self.source, self.base_period, self.latitude, self.longitude = "t", "1981-2010", 0, 0

    def for_date(self, _):
        return self.d


@pytest.fixture
def client_for(monkeypatch):
    ai_text.reset_for_tests()
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY", "AI_PROVIDERS"):
        monkeypatch.delenv(k, raising=False)

    def make(kind, pm25=20.0):
        w = _weather(kind)
        for mod in (risk, hw, alerts_route):
            monkeypatch.setattr(mod, "get_weather_hourly", w)

        def fake_aq(lat, lon, days=5):
            start = dt.datetime.combine(dt.date.today(), dt.time())
            n = days * 24
            return {"hourly": {"time": [(start + dt.timedelta(hours=i)).strftime("%Y-%m-%dT%H:00")
                                        for i in range(n)],
                               "pm2_5": [pm25] * n, "ozone": [40.0] * n}}
        monkeypatch.setattr(risk, "fetch_air_quality", fake_aq)
        monkeypatch.setattr(hw, "get_cached_official_alerts_for_location", lambda **k: (None, False))
        monkeypatch.setattr(hw, "get_official_alerts_for_location",
                            lambda **k: (_ for _ in ()).throw(RuntimeError("offline")))
        monkeypatch.setattr(hw, "_schedule_official_refresh", lambda *a, **k: None)
        monkeypatch.setattr(hw.climatology, "get_normals", lambda lat, lon, **k: _N(kind))
        return TestClient(app)
    return make


def _get(c, persona="general", **extra):
    r = c.get("/me/briefing", params={"latitude": 28.61, "longitude": 77.21, "country_code": "IN",
                                      "persona": persona, **extra})
    assert r.status_code == 200, r.text
    return r.json()


def test_hot_day_is_heat_mode(client_for):
    js = _get(client_for("hot"), "outdoor_worker")
    assert js["mode"] == "heat"
    assert js["headline_source"] == "rules"  # no AI keys in tests
    assert len(js["hours"]) == 24 and any(h["yours"] for h in js["hours"])
    assert len(js["days"]) == 10
    assert js["steps"] and js["emergency"]


def test_cold_day_gets_cold_guidance(client_for):
    js = _get(client_for("cold"), "commuter")
    assert js["mode"] == "cold"
    text = " ".join([js["headline"], *js["steps"]]).lower()
    assert "warm" in text or "layer" in text
    assert "shade" not in text and "heat" not in js["headline"].lower()


def test_mild_day_is_not_a_warning(client_for):
    js = _get(client_for("mild"))
    assert js["mode"] == "mild"
    assert js["level"] == "green"
    assert js["emergency"] is None


def test_guidance_changes_with_weather(client_for):
    hot = _get(client_for("hot"))
    mild = _get(client_for("mild"))
    assert hot["headline"] != mild["headline"]
    assert hot["steps"] != mild["steps"]


def test_air_in_plain_words(client_for):
    js = _get(client_for("mild", pm25=95.0))
    air = js["today"]["air"]
    assert air["label"] and air["meaning"]
    assert "pollut" in air["label"].lower()
    assert any((h.get("air") or {}).get("label") for h in js["hours"])


def test_bad_persona_422(client_for):
    r = client_for("mild").get("/me/briefing", params={"latitude": 1, "longitude": 1, "persona": "x"})
    assert r.status_code == 422


# --- AI chain -----------------------------------------------------------

def _providers(monkeypatch, **fns):
    for name in ai_text.DEFAULT_ORDER:
        monkeypatch.setitem(ai_text.PROVIDERS, name, fns.get(name, lambda p: None))


def test_ai_claude_first(client_for, monkeypatch):
    c = client_for("hot")
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(k, "test")
    _providers(monkeypatch, claude=lambda p: "Stay in shade from noon to 4 PM today.",
               gemini=lambda p: "gemini line")
    js = _get(c, "outdoor_worker")
    assert js["headline_source"] == "claude"
    assert js["headline"] == "Stay in shade from noon to 4 PM today."
    assert js["rules_headline"]


def test_ai_falls_back_gemini_then_openai_then_rules(monkeypatch):
    ai_text.reset_for_tests()
    for k in ("ANTHROPIC_API_KEY", "GEMINI_API_KEY", "OPENAI_API_KEY"):
        monkeypatch.setenv(k, "test")
    monkeypatch.delenv("AI_PROVIDERS", raising=False)

    def boom(p):
        raise RuntimeError("down")
    _providers(monkeypatch, claude=boom, gemini=lambda p: "Gemini says drink water")
    assert ai_text.one_liner({"a": 1}, "rule") == ("Gemini says drink water.", "gemini")

    ai_text.reset_for_tests()
    _providers(monkeypatch, claude=boom, gemini=boom, openai=lambda p: "OpenAI line.")
    assert ai_text.one_liner({"a": 2}, "rule") == ("OpenAI line.", "openai")

    ai_text.reset_for_tests()
    _providers(monkeypatch, claude=boom, gemini=boom, openai=boom)
    assert ai_text.one_liner({"a": 3}, "rule") == ("rule", "rules")
    # failed providers rest, so the next call does not wait on them again
    calls = []
    _providers(monkeypatch, claude=lambda p: calls.append(1) or "x.")
    assert ai_text.one_liner({"a": 4}, "rule") == ("rule", "rules")
    assert calls == []


def test_ai_skips_missing_keys_and_caches(monkeypatch):
    ai_text.reset_for_tests()
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("GEMINI_API_KEY", raising=False)
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    calls = []

    def oa(p):
        calls.append(p)
        return "Cool evening, good for a walk."
    _providers(monkeypatch, claude=lambda p: 1 / 0, openai=oa)
    assert ai_text.one_liner({"b": 1}, "rule")[1] == "openai"
    assert ai_text.one_liner({"b": 1}, "rule")[1] == "openai"
    assert len(calls) == 1


def test_ai_rejects_bad_text():
    assert ai_text.clean("") is None
    assert ai_text.clean("x" * 300) is None
    assert ai_text.clean("See http://spam") is None
    assert ai_text.clean('"Drink water often"') == "Drink water often."


def test_ai_off_switch(monkeypatch):
    ai_text.reset_for_tests()
    monkeypatch.setenv("AI_TEXT_ENABLED", "false")
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    assert ai_text.one_liner({"c": 1}, "rule") == ("rule", "rules")


def test_status_never_shows_keys(monkeypatch, client_for):
    monkeypatch.setenv("ANTHROPIC_API_KEY", "sk-secret-value")
    js = client_for("mild").get("/me/ai-status").json()
    assert js["providers"]["claude"]["configured"] is True
    assert "sk-secret-value" not in str(js)


def test_wind_chill_and_air_words():
    assert briefing.wind_chill(0, 20) < 0
    assert briefing.air_words({"category": "very_poor", "aqi": 320})["level"] == "very_poor"


def test_status_shows_last_error_without_key(monkeypatch):
    ai_text.reset_for_tests()
    monkeypatch.setenv("GEMINI_API_KEY", "secret-gem-key")
    monkeypatch.delenv("ANTHROPIC_API_KEY", raising=False)
    monkeypatch.delenv("OPENAI_API_KEY", raising=False)

    def bad(p):
        raise RuntimeError("404 model not found for key secret-gem-key")
    _providers(monkeypatch, gemini=bad)
    ai_text.one_liner({"z": 1}, "rule")
    err = ai_text.status()["providers"]["gemini"]["last_error"]
    assert "404" in err and "secret-gem-key" not in err


def test_day_condition_prefers_rain_then_most_common():
    from wavewarn.heatwave.briefing import day_condition

    def row(h, c):
        return {"hour": h, "h": {"weather": {"condition": c, "condition_label": c.title()}}}

    assert day_condition([row(9, "clear"), row(10, "rain"), row(11, "rain"), row(12, "clear")])[0] == "rain"
    assert day_condition([row(9, "clear"), row(10, "cloudy"), row(11, "cloudy")])[0] == "cloudy"
    assert day_condition([]) == (None, None)


def test_heat_explain_words():
    from wavewarn.heatwave.briefing import heat_explain
    hw = {"heatwave": {"status": "heatwave", "normal_max_c": 38.0, "departure_c": 5.0}, "alert": {"reason": "x"}}
    e = heat_explain(hw, 43.0)
    assert e["explain"].startswith("Heatwave: +5° above the normal 38°")
    no = {"heatwave": {"status": "none", "normal_max_c": 38.0, "departure_c": 2.0, "threshold_c": 40.0}}
    assert "Not a heatwave: 2° above the normal 38°" in heat_explain(no, 39.0)["explain"]
    assert "40° heatwave line" in heat_explain(no, 39.0)["explain"]
    assert heat_explain({}, None)["status"] == "unknown"


def test_ai_quick_does_not_wait_for_slow_provider(monkeypatch):
    import time as _t
    ai_text.reset_for_tests()
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test")
    monkeypatch.setenv("AI_PROVIDERS", "claude")

    def slow(p):
        _t.sleep(0.3)
        return "Slow but good line."
    _providers(monkeypatch, claude=slow)
    assert ai_text.one_liner_quick({"q": 1}, "rule", wait_s=0.01) == ("rule", "rules")
    _t.sleep(0.5)
    assert ai_text.one_liner_quick({"q": 1}, "rule", wait_s=0.01) == ("Slow but good line.", "claude")
