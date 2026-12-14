import pytest

from wavewarn.heatwave import safe_hours as safe
from wavewarn.heatwave.heat_profile import compute_limit

pytest.importorskip("fastapi")
from test_briefing import client_for  # noqa: E402,F401  (fixture)


def _hour(h, temp, *, hi=None, wbgt=None, uv=0.0, rain=0, code=0, aq=None):
    return {
        "hour": h,
        "weather": {"temperature_c": temp, "uv_index": uv, "wind_speed_kmh": 5,
                    "precipitation_probability_percent": rain, "weather_code": code,
                    "condition_label": "Clear"},
        "risk": {"drivers": {"heat_index_c": hi if hi is not None else temp,
                             "wbgt_proxy_c": wbgt}},
        "air_quality": aq,
    }


def _day(date, temps, **kw):
    return {"date": date, "daily": {"max_temperature_c": max(temps.values())},
            "hourly": [_hour(h, t, **kw) for h, t in temps.items()]}


HOT = {h: (30 if h < 10 else 40 if h < 17 else 31) for h in range(24)}


def _limit(**kw):
    return lambda i, high: compute_limit(**kw)


def test_hot_afternoon_is_avoid_for_a_usual_adult():
    lim = compute_limit()  # 39
    out = safe.build(forecast={"days": [_day("2026-05-01", HOT)]}, today="2026-05-01",
                     limit_for_day=lambda i, h: lim)
    d = out["days"][0]
    kinds = [(w["kind"], w["from"], w["to"]) for w in d["windows"]]
    assert kinds == [("ok", 5, 9), ("avoid", 10, 16), ("ok", 17, 21)]
    assert d["summary"] == "Safe until 10 AM · Avoid 10 AM–5 PM · Safe again after 5 PM"
    assert d["status"] == "avoid" and d["safe_hours"] == 10
    avoid = d["windows"][1]
    assert avoid["reasons"][0].startswith("Feels up to 40°, above your 39° limit")


def test_more_sensitive_person_gets_fewer_safe_hours():
    temps = {h: (30 if h < 9 else 35 if h < 18 else 30) for h in range(24)}
    fc = {"days": [_day("2026-05-01", temps)]}
    usual = safe.build(forecast=fc, today="2026-05-01", limit_for_day=_limit())
    older = safe.build(forecast=fc, today="2026-05-01",
                       limit_for_day=_limit(age="older", health=["heart"]))
    assert usual["days"][0]["status"] in ("ok", "care")
    assert older["days"][0]["status"] == "avoid"
    assert older["days"][0]["safe_hours"] < usual["days"][0]["safe_hours"] + 1


def test_best_time_for_a_two_hour_trip_is_the_coolest_safe_stretch():
    out = safe.build(forecast={"days": [_day("2026-05-01", HOT)]}, today="2026-05-01",
                     limit_for_day=_limit(), activity="travel", travel_mode="two_wheeler",
                     duration_h=2)
    s = out["days"][0]["slots"]
    assert s["best"]["kind"] == "ok" and s["best"]["verdict"] == "Good time"
    assert s["best"]["to"] < 10 or s["best"]["from"] >= 17
    assert s["next"] is not None and s["next"]["kind"] == "ok"
    assert s["worst"]["kind"] == "avoid" and 10 <= s["worst"]["from"] <= 15
    assert out["travel_mode_label"] == "Two-wheeler or cycle"


def test_long_task_with_no_safe_stretch_suggests_splitting():
    temps = {h: (30 if h in (5, 6, 7, 19, 20, 21) else 40) for h in range(24)}
    out = safe.build(forecast={"days": [_day("2026-05-01", temps)]}, today="2026-05-01",
                     limit_for_day=_limit(), activity="errands", duration_h=4)
    d = out["days"][0]
    assert d["slots"]["best"]["kind"] != "ok"
    assert any(t.startswith("No single safe stretch") for t in d["tips"])


def test_car_with_ac_is_one_level_softer():
    fc = {"days": [_day("2026-05-01", HOT)]}
    bike = safe.build(forecast=fc, today="2026-05-01", limit_for_day=_limit(),
                      activity="travel", travel_mode="two_wheeler")
    car = safe.build(forecast=fc, today="2026-05-01", limit_for_day=_limit(),
                     activity="travel", travel_mode="car_ac")
    assert bike["days"][0]["status"] == "avoid"
    assert car["days"][0]["status"] == "care"
    assert any("children or pets" in t for t in car["days"][0]["tips"])


def test_outdoor_work_gets_a_work_rest_plan():
    temps = {h: 30 for h in range(24)}
    wbgt = {**{h: 26 for h in range(24)}, 11: 28, 12: 29.5, 13: 31, 14: 33, 15: 33}
    day = {"date": "2026-05-01", "daily": {"max_temperature_c": 30},
           "hourly": [_hour(h, temps[h], wbgt=wbgt[h]) for h in range(24)]}
    out = safe.build(forecast={"days": [day]}, today="2026-05-01", limit_for_day=_limit(),
                     activity="work", duration_h=8)
    plan = out["days"][0]["work_plan"]
    assert [p["pattern"] for p in plan] == ["normal", "45/15", "30/30", "15/45", "stop", "normal"]
    assert plan[4]["span"] == "2 PM–4 PM" and plan[4]["kind"] == "avoid"
    assert "Stop heavy work" in plan[4]["text"]
    # Sensitive workers reach each step at a lower WBGT.
    sens = safe.build(forecast={"days": [day]}, today="2026-05-01",
                      limit_for_day=_limit(age="older"), activity="work")
    assert sens["days"][0]["work_plan"][1]["from"] < plan[1]["from"] or \
        sens["days"][0]["work_plan"][1]["pattern"] != "45/15"


def test_bad_air_and_storms_make_safe_hours_care():
    temps = {h: 26 for h in range(24)}
    bad_air = {"aqi": 320, "category": "very_poor", "dominant": "pm25", "standard": "naqi"}
    day = {"date": "2026-05-01", "daily": {"max_temperature_c": 26},
           "hourly": [_hour(h, 26, aq=bad_air if h == 8 else None,
                            code=95 if h == 18 else 0) for h in range(24)]}
    out = safe.build(forecast={"days": [day]}, today="2026-05-01", limit_for_day=_limit(),
                     activity="exercise")
    by = {h["hour"]: h for h in out["days"][0]["hours"]}
    assert by[8]["kind"] == "care" and "Very polluted air" in by[8]["reasons"]
    assert by[18]["kind"] == "care" and "Thunderstorm likely" in by[18]["reasons"]
    assert by[10]["kind"] == "ok"


def test_cold_morning_is_care_and_stricter_for_older_people():
    temps = {h: (5 if h < 9 else 15) for h in range(24)}
    fc = {"days": [_day("2026-01-05", temps)]}
    adult = safe.build(forecast=fc, today="2026-01-05", limit_for_day=_limit())
    older = safe.build(forecast=fc, today="2026-01-05", limit_for_day=_limit(age="older"),
                       cold_sensitive=True)
    assert adult["days"][0]["windows"][0]["kind"] == "care"
    assert older["days"][0]["windows"][0]["kind"] == "avoid"
    assert any("layers" in t for t in adult["days"][0]["tips"])


def test_morning_message_only_on_days_with_something_to_avoid():
    lim = compute_limit()
    hot = safe.build(forecast={"days": [_day("2026-05-01", HOT)]}, today="2026-05-01",
                     limit_for_day=lambda i, h: lim)["days"][0]
    msg = safe.morning_message(hot)
    assert msg["title"] == "Avoid being out 10 AM–5 PM"
    assert "Safe: 5 AM–10 AM, 5 PM–10 PM" in msg["body"]
    calm = safe.build(forecast={"days": [_day("2026-05-01", {h: 25 for h in range(24)})]},
                      today="2026-05-01", limit_for_day=lambda i, h: lim)["days"][0]
    assert safe.morning_message(calm) is None


def test_route_returns_three_days_for_a_hot_place(client_for):
    c = client_for("hot")
    r = c.get("/me/safe-hours", params={"latitude": 28.61, "longitude": 77.21,
                                        "country_code": "IN", "activity": "travel",
                                        "travel_mode": "walk", "duration_h": 1.5,
                                        "age": "older"})
    assert r.status_code == 200, r.text
    js = r.json()
    assert js["activity"] == "travel" and js["travel_mode"] == "walk"
    assert len(js["days"]) == 3
    assert js["days"][0]["label"] == "Today" and js["days"][1]["label"] == "Tomorrow"
    d1 = js["days"][1]
    assert d1["windows"] and d1["summary"] and d1["slots"]["best"]
    assert d1["status"] == "avoid"  # 44° afternoons for an older person
    bad = c.get("/me/safe-hours", params={"latitude": 1, "longitude": 1, "activity": "x"})
    assert bad.status_code == 422
