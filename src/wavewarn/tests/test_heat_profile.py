from wavewarn.heatwave.briefing import day_plan
from wavewarn.heatwave.heat_profile import BASE_LIMIT_C, compute_limit, parse_health


def test_default_is_base_limit():
    lim = compute_limit()
    assert lim.limit_c == BASE_LIMIT_C and lim.reasons == []


def test_two_people_same_city_get_different_limits():
    local = compute_limit(age="adult", routine="indoor", cooling="ac", home_summer_high_c=41)
    visitor = compute_limit(age="older", health=parse_health("heart,bp"), routine="outdoor",
                            cooling="fan", home_summer_high_c=27, home_month_high_c=24,
                            place_high_c=42, days_here=2)
    assert local.limit_c >= 40
    assert visitor.limit_c <= 33
    texts = " ".join(r["text"] for r in visitor.reasons)
    assert "mild summers" in texts and "2 weeks" in texts and "Health" in texts


def test_newcomer_adjusts_over_two_weeks():
    kw = dict(home_month_high_c=25, place_high_c=41)
    d1 = compute_limit(days_here=0, **kw).limit_c
    d10 = compute_limit(days_here=10, **kw).limit_c
    d20 = compute_limit(days_here=20, **kw).limit_c
    assert d1 < d10 <= d20 == BASE_LIMIT_C


def test_parse_health_ignores_unknown():
    assert parse_health("heart, junk,LUNG,heart") == ["heart", "lung"]


def _rows(feels):
    return [{"hour": h, "feels": f} for h, f in feels]


def test_day_plan_words():
    lim = compute_limit()  # 39
    rows = _rows([(h, 30 + (h - 6) * 1.5 if h < 15 else 44 - (h - 15) * 2.5) for h in range(0, 24)])
    p = day_plan(rows, lim)
    assert p["status"] == "avoid"
    assert p["text"].startswith("Fine until") and "Avoid" in p["text"] and "Fine after" in p["text"]
    assert p["hours_over"] > 0 and p["over_by_c"] > 0


def test_day_plan_all_fine():
    p = day_plan(_rows([(h, 25) for h in range(6, 21)]), compute_limit())
    assert p["text"] == "Fine for you all day" and p["status"] == "ok"


def test_used_to_climate_and_recent_heat():
    from wavewarn.heatwave.heat_profile import compute_limit
    cool = compute_limit(used_to="cool")
    hot = compute_limit(used_to="very_hot")
    assert cool.limit_c == 36.0 and hot.limit_c == 40.0
    new = compute_limit(used_to="hot", recent="new")
    assert new.limit_c == 36.0
    assert any("new to you" in r["text"] for r in new.reasons)
    # A home town wins over the general answer.
    home = compute_limit(used_to="cool", home_summer_high_c=40)
    assert home.limit_c == 40.0


def test_openmeteo_backoff_skips_calls(monkeypatch):
    from wavewarn.utils import openmeteo_gate, openmeteo_weather_client as om
    openmeteo_gate.reset()
    calls = []

    class R:
        status_code = 429
        request = None
        text = ""
        headers = {}

    class C:
        def __init__(self, *a, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): return False
        def get(self, *a, **k):
            calls.append(1)
            return R()

    monkeypatch.setattr(om.httpx, "Client", C)
    monkeypatch.setattr(om.time, "sleep", lambda s: (_ for _ in ()).throw(AssertionError("no retry on 429")))
    import pytest
    with pytest.raises(om.OMWeatherError):
        om._fetch_full(1.0, 2.0)
    assert len(calls) == 1 and openmeteo_gate.blocked()
    with pytest.raises(om.OMWeatherError):
        om._fetch_full(1.0, 2.0)
    assert len(calls) == 1
    openmeteo_gate.reset()


def test_server_error_is_json_with_cors():
    from fastapi.testclient import TestClient
    from wavewarn.main import app

    @app.get("/__boom_test")
    def boom():
        raise RuntimeError("x")

    c = TestClient(app, raise_server_exceptions=False)
    r = c.get("/__boom_test", headers={"Origin": "http://localhost:1234"})
    assert r.status_code == 500 and r.json()["error"] == "RuntimeError"
    assert r.headers.get("access-control-allow-origin")
