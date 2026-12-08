import pytest

from wavewarn.heatwave.imd_coldwave import (
    classify_day_cold_departure, classify_day_cold_imd, cold_day_levels,
    evaluate_coldwave, find_cold_spells,
)
from wavewarn.tests.test_imd_heatwave import _FlatNormals, _call, client  # noqa: F401


def s(tmin, nmin, **kw):
    return classify_day_cold_imd(tmin, nmin, **kw).status


def test_plains_departure_bands():
    assert s(8.0, 13.0) == "cold_wave"            # 5 below, Tmin <= 10
    assert s(6.0, 13.0) == "severe_cold_wave"     # 7 below
    assert s(9.0, 13.0) == "none"                 # only 4 below
    assert s(12.0, 18.0) == "none"                # 6 below but above 10 C: not eligible


def test_plains_absolute():
    assert s(3.5, 5.0) == "cold_wave"             # <= 4 C even near normal
    assert s(2.0, 5.0) == "severe_cold_wave"
    assert s(3.0, None) == "cold_wave"            # no normal needed
    assert s(8.0, None) == "unknown"              # cold enough to matter, no normal


def test_coastal_and_hilly():
    assert s(14.0, 19.0, region_type="coastal") == "cold_wave"
    assert s(16.0, 22.0, region_type="coastal") == "none"
    assert s(-1.0, 4.0, region_type="hilly") == "cold_wave"
    assert s(1.0, 7.0, region_type="hilly") == "none"     # above 0 C
    assert s(3.0, 4.0, region_type="hilly") == "none"     # no absolute path in hills


def test_cold_day_flag():
    d = classify_day_cold_imd(12.0, 11.0, tmax=15.0, normal_max=21.0)
    assert d.status == "none" and d.cold_day == "cold_day"
    d = classify_day_cold_imd(12.0, 11.0, tmax=13.0, normal_max=21.0)
    assert d.cold_day == "severe_cold_day"


def test_outside_india():
    assert classify_day_cold_departure(-6.0, 0.0).status == "cold_wave"
    assert classify_day_cold_departure(-3.0, 0.0).status == "none"
    assert classify_day_cold_departure(None, 0.0).status == "unknown"


def _days(statuses):
    return [{"date": f"2027-01-0{i + 1}", "min_temperature_c": 3.0,
             "coldwave": {"status": st}} for i, st in enumerate(statuses)]


def test_levels_and_spells():
    days = _days(["none", "cold_wave", "severe_cold_wave", "severe_cold_wave", "none"])
    assert [l["level"] for l in cold_day_levels(days)] == [
        "green", "orange", "orange", "orange", "green"]
    sp = find_cold_spells(days, 2)
    assert sp[0]["days"] == 3 and sp[0]["category"] == "severe_cold_wave"
    assert [l["level"] for l in cold_day_levels(_days(["cold_wave", "none"]))][0] == "yellow"


def test_evaluate_without_normals_outside_india():
    days = [{"date": "2027-01-01", "min_temperature_c": -10.0, "max_temperature_c": 0.0}]
    out = evaluate_coldwave(days, None, is_india=False)
    assert out["alert"] is None and days[0]["coldwave"] is None


def test_route_delhi_cold_wave(client, monkeypatch):  # noqa: F811
    hw, c = client
    # test weather: daily min = max - 12, so mins are 9, 3, 2, 1, 9
    js = _call(c, hw, monkeypatch, [21, 15, 14, 13, 21], _FlatNormals(21.0, 8.0, 24.0))
    days = js["daily"]
    assert [d["coldwave"]["status"] for d in days] == [
        "none", "cold_wave", "severe_cold_wave", "severe_cold_wave", "none"]
    cw = js["coldwave"]
    assert cw["rule"] == "imd_style_cold"
    assert cw["alert"]["level"] == "orange"
    assert cw["spells"][0]["days"] == 3
    assert "heater" in cw["advice"]
    assert [d["cold_alert"]["level"] for d in days][1] == "orange"
    # heat side unaffected
    assert js["heatwave"]["alert"]["level"] == "green"


def test_route_hot_week_has_green_cold(client, monkeypatch):  # noqa: F811
    hw, c = client
    js = _call(c, hw, monkeypatch, [38, 41, 43], _FlatNormals(36.0, 26.0, 39.0))
    assert js["coldwave"]["alert"]["level"] == "green"
    assert js["coldwave"]["advice"] is None


def test_alert_engine_sends_cold_wave():
    from wavewarn.heatwave.alert_engine import evaluate
    from wavewarn.heatwave.personas import get_persona
    daily = [
        {"date": "2027-01-01", "min_temperature_c": 3.0, "max_temperature_c": 15.0,
         "alert": {"level": "green"},
         "cold_alert": {"level": "orange", "reason": "Severe cold wave on 2 days in a row."}},
        {"date": "2027-01-02", "min_temperature_c": 2.0, "max_temperature_c": 14.0,
         "alert": {"level": "green"},
         "cold_alert": {"level": "orange", "reason": "Severe cold wave on 2 days in a row."}},
    ]
    out = evaluate(persona=get_persona("older_adult"), heatwave={"daily": daily},
                   forecast={"days": []}, latitude=28.61, longitude=77.21, today="2027-01-01")
    cold = [a for a in out["alerts"] if a["kind"] == "cold_wave"]
    assert len(cold) == 1
    assert cold[0]["level"] == "orange" and "today" in cold[0]["title"]
    assert "Lows down to 2°C" in cold[0]["body"] and "heater" in cold[0]["body"]
    # a yellow cold wave does not reach an orange-threshold persona
    for d in daily:
        d["cold_alert"]["level"] = "yellow"
    out = evaluate(persona=get_persona("general"), heatwave={"daily": daily},
                   forecast={"days": []}, latitude=28.61, longitude=77.21, today="2027-01-01")
    assert not [a for a in out["alerts"] if a["kind"] == "cold_wave"]
