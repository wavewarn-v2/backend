"""Watch over someone, evening warnings, fixed actions, storm and rain alerts."""

import json
from datetime import datetime, timezone

import pytest
from fastapi.testclient import TestClient

from wavewarn.heatwave import actions, alert_engine, evening, push_runner, watch
from wavewarn.heatwave.personas import get_persona
from wavewarn.main import app
from wavewarn.utils import fcm, watch_store

from test_push import _fake_sa

CARER = "c" * 40
ELDER = "e" * 40


def day(date, temps, code=1, prob=0, codes=None):
    """A forecast day: temps is a 24-item list (or a function of the hour)."""
    hours = []
    for h in range(24):
        t = temps(h) if callable(temps) else temps[h]
        hours.append({"hour": h,
                      "weather": {"temperature_c": t, "wind_speed_kmh": 5,
                                  "weather_code": (codes or {}).get(h, code),
                                  "precipitation_probability_percent": prob},
                      "risk": {"score": 10, "drivers": {"heat_index_c": t,
                                                        "wbgt_proxy_c": t - 8}}})
    return {"date": date, "hourly": hours, "daily": {"max_temperature_c": max(
        x["weather"]["temperature_c"] for x in hours)}}


def hot(peak, low):
    """Cool at dawn, peak at 3 PM."""
    return lambda h: low + (peak - low) * max(0.0, 1 - abs(h - 15) / 9)


DATES = ["2026-05-%02d" % d for d in range(1, 11)]


def forecast(peak=44, low=31, n=6):
    return {"days": [day(DATES[i], hot(peak, low)) for i in range(n)]}


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.delenv("WAVEWARN_DB_URL", raising=False)
    monkeypatch.delenv("WAVEWARN_FORECAST_DB_URL", raising=False)
    monkeypatch.setenv("WAVEWARN_PUSH_DB", str(tmp_path / "push.sqlite3"))
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", json.dumps(_fake_sa()))


# ------------------------------------------------------------ actions and levels

def test_every_alert_has_fixed_actions_and_level_name():
    fc = {"days": [day(DATES[0], hot(46, 30), codes={17: 95}), day(DATES[1], hot(46, 30))]}
    out = alert_engine.evaluate(persona=get_persona("general"), heatwave={"daily": []},
                                forecast=fc, latitude=28.6, longitude=77.2, today=DATES[0],
                                country_code="IN", heat_limit_c=37)
    assert out["alerts"]
    for a in out["alerts"]:
        assert a["actions"], a["kind"]
        assert a["level_name"] in ("Yellow", "Orange", "Red")
    storm = [a for a in out["alerts"] if a["kind"] == "storm"]
    assert storm and "5 PM" in storm[0]["body"]
    assert any("thunder" in s.lower() for s in storm[0]["actions"])


def test_actions_use_local_emergency_number():
    assert any("108 or 112" in s for s in actions.actions_for("heatwave", "red", "IN"))
    assert any("911" in s for s in actions.actions_for("heatwave", "red", "US"))
    assert any("112" in s for s in actions.actions_for("heatwave", "red", None))
    g = actions.guide("AU")
    assert g["emergency_number"] == "000" and len(g["levels"]) == 3


def test_heavy_rain_needs_two_hours_and_floods_after_four():
    one = {"days": [day(DATES[0], [25] * 24, codes={10: 65}, prob=90)]}
    assert not [a for a in alert_engine._rain_alerts(one["days"], "k", DATES[0])]
    many = {"days": [day(DATES[0], [25] * 24, codes={h: 65 for h in range(10, 16)}, prob=90)]}
    a = alert_engine._rain_alerts(many["days"], "k", DATES[0])
    assert a and a[0].kind == "heavy_rain" and a[0].level == "red" and "flood" in a[0].body
    low_chance = {"days": [day(DATES[0], [25] * 24, codes={10: 65, 11: 65}, prob=30)]}
    assert not alert_engine._rain_alerts(low_chance["days"], "k", DATES[0])


def test_push_body_adds_first_action():
    a = {"body": "Hot day.", "actions": ["Drink water", "Rest"]}
    assert push_runner.with_action(a) == "Hot day. Now: Drink water."
    assert push_runner.with_action({"body": "Drink water now.", "actions": ["drink water now"]}) \
        == "Drink water now."


# ------------------------------------------------------------ evening

def test_hot_night_and_hot_run():
    a = evening.assess(forecast(peak=44, low=31), DATES[0], 39)
    assert a["night"]["kind"] == "hot_night" and a["night"]["level"] == "red"  # 4+ nights lift it
    assert a["night"]["nights_in_a_row"] >= 4
    assert a["run"]["days"] == 5 and a["run"]["level"] == "red"
    m = evening.evening_message(a, "IN")
    assert m["title"].startswith("Hot night tonight") and "Tonight:" in m["body"]


def test_cool_night_no_message_and_cold_night():
    a = evening.assess(forecast(peak=30, low=18), DATES[0], 39)
    assert a["night"] is None and a["run"] is None and evening.evening_message(a) is None
    cold = {"days": [day(DATES[i], lambda h: 1 if h < 7 or h > 20 else 9) for i in range(3)]}
    c = evening.assess(cold, DATES[0], 39)
    assert c["night"]["kind"] == "cold_night" and c["night"]["level"] == "orange"
    assert "cold" in evening.evening_message(c)["title"].lower()


def test_evening_push_once_per_day():
    from wavewarn.utils import push_store

    push_store.upsert_device(CARER, "android", "general", 330,
                             [{"name": "Home", "lat": 28.6, "lon": 77.2, "country_code": "IN",
                               "role": "home"}])
    sent = []
    msg = {"title": "Hot night tonight: no cooler than 31°", "body": "x", "kind": "hot_night",
           "level": "orange"}
    six_pm_ist = datetime(2026, 5, 1, 13, 0, tzinfo=timezone.utc)
    for _ in range(2):
        push_runner.run_once(check=lambda *a, **k: {"alerts": []},
                             send=lambda *a, **k: sent.append(a) or "ok",
                             now_utc=six_pm_ist, plan=lambda *a: None,
                             evening=lambda *a: msg, watch_risk=lambda p: {"level": "green"})
    assert len(sent) == 1 and sent[0][1].startswith("Home: Hot night")


# ------------------------------------------------------------ watch: risk

def test_day_risk_for_an_older_person():
    r = watch.day_risk(forecast(peak=42, low=27), DATES[0], 36, "IN")
    assert r["level"] == "red" and r["kind"] == "heatwave" and "36°" in r["text"]
    assert r["actions"]
    mild = watch.day_risk(forecast(peak=30, low=20), DATES[0], 36, "IN")
    assert mild["level"] == "green" and mild["actions"] == []


def test_limit_for_uses_age_when_not_set():
    assert watch.limit_for({"heat_limit_c": 34}) == 34
    assert watch.limit_for({"age": "older"}) < watch.limit_for({"age": "adult"})


# ------------------------------------------------------------ watch: API + runner

def _add(c, **kw):
    body = {"name": "Amma", "place": {"name": "Hyderabad", "lat": 17.38, "lon": 78.48,
                                      "country_code": "IN"},
            "carer_token": CARER, "checkin_hour": 9, "wait_hours": 2, "mode": "app"}
    body.update(kw)
    return c.post("/watch/people", json=body)


def test_add_join_checkin_flow(monkeypatch):
    sends = []
    monkeypatch.setattr(fcm, "send", lambda *a, **k: sends.append((a, k)) or "ok")
    monkeypatch.setattr(watch, "_default_risk", lambda p: {"level": "orange", "text": "Hot.",
                                                           "actions": ["Fan on"], "kind": "heatwave"})
    c = TestClient(app)
    r = _add(c)
    assert r.status_code == 200
    person, key = r.json()["person"], r.json()["carer_key"]
    code = person["invite_code"]
    assert code and len(code) == 6 and not person["linked"]
    assert "carer_key" not in c.get(f"/watch/people/{person['id']}", params={"key": key}).json()
    assert c.get(f"/watch/people/{person['id']}", params={"key": "wrong"}).status_code == 404

    j = c.post("/watch/join", json={"code": code.lower(), "token": ELDER})
    assert j.status_code == 200
    ek = j.json()["key"]
    assert sends and "linked" in sends[-1][0][1]
    assert c.post("/watch/join", json={"code": code, "token": ELDER}).status_code == 404  # used up

    st = c.get(f"/watch/people/{person['id']}", params={"key": key}).json()
    assert st["linked"] and st["invite_code"] is None and st["today"]["level"] == "orange"

    ok = c.post("/watch/checkin", json={"id": person["id"], "key": ek, "status": "ok"})
    assert ok.status_code == 200 and ok.json()["family_told"]  # risky day: tell the family
    assert "is okay" in sends[-1][0][1]
    help_ = c.post("/watch/checkin", json={"id": person["id"], "key": ek, "status": "help"})
    assert help_.json()["family_told"] and sends[-1][1].get("high") is True
    assert c.post("/watch/checkin", json={"id": person["id"], "key": key, "status": "ok"}) \
        .status_code == 404  # carer key can't check in
    hist = c.get(f"/watch/people/{person['id']}", params={"key": key}).json()["history"]
    assert hist[0]["status"] == "help"

    me = c.get(f"/watch/me/{person['id']}", params={"key": ek}).json()
    assert me["name"] == "Amma" and me["today_checkin"]["status"] == "help"

    assert c.delete(f"/watch/people/{person['id']}", params={"key": key}).json()["ok"]
    assert watch_store.get(person["id"]) is None


def test_runner_asks_then_alerts_family_once():
    p = watch_store.create(name="Amma", place={"lat": 17.38, "lon": 78.48, "country_code": "IN"},
                           carer_token=CARER, age="older", heat_limit_c=None, utc_offset_min=330,
                           checkin_hour=9, wait_hours=2, every_day=False, mode="app")
    watch_store.join(p["invite_code"], ELDER, 330)
    sent = []

    def send(token, title, body, data, high=False):
        sent.append((token, title, data.get("action"), high))
        return "ok"

    risky = lambda person: {"level": "orange", "text": "Feels 44° today.", "actions": ["Fan on"],
                            "kind": "heatwave"}
    at = lambda h, m=0: datetime(2026, 5, 1, h, m, tzinfo=timezone.utc)  # IST = UTC + 5:30
    watch.run(send=send, now_utc=at(3, 0), risk=risky)        # 8:30 AM: too early
    assert sent == []
    watch.run(send=send, now_utc=at(3, 40), risk=risky)       # 9:10 AM: ask
    assert sent == [(ELDER, "Good morning, Amma. Are you okay today?", "checkin", False)]
    watch.run(send=send, now_utc=at(4, 40), risk=risky)       # 10:10: still waiting
    assert len(sent) == 1
    watch.run(send=send, now_utc=at(5, 40), risk=risky)       # 11:10: no reply -> family
    assert sent[-1][0] == CARER and sent[-1][2] == "missed" and sent[-1][3] is True
    watch.run(send=send, now_utc=at(6, 40), risk=risky)       # never twice
    assert len(sent) == 2


def test_runner_quiet_on_ordinary_day_unless_every_day_and_reply_stops_alert():
    p = watch_store.create(name="Appa", place={"lat": 17.38, "lon": 78.48}, carer_token=CARER,
                           age="older", heat_limit_c=None, utc_offset_min=330, checkin_hour=9,
                           wait_hours=1, every_day=False, mode="app")
    j = watch_store.join(p["invite_code"], ELDER, 330)
    sent = []
    send = lambda token, title, body, data, high=False: sent.append(data["action"]) or "ok"
    calm = lambda person: {"level": "green", "text": "Ordinary day.", "actions": [], "kind": None}
    watch.run(send=send, now_utc=datetime(2026, 5, 1, 4, 0, tzinfo=timezone.utc), risk=calm)
    assert sent == []
    watch_store.update(p["id"], every_day=True)
    watch.run(send=send, now_utc=datetime(2026, 5, 1, 4, 0, tzinfo=timezone.utc), risk=calm)
    assert sent == ["checkin"]
    watch_store.checkin(p["id"], "2026-05-01", "ok")
    watch.run(send=send, now_utc=datetime(2026, 5, 1, 6, 0, tzinfo=timezone.utc), risk=calm)
    assert sent == ["checkin"]  # replied: no alert to the family
    assert j["elder_key_new"]


def test_call_mode_reminds_carer_on_risky_days_only():
    watch_store.create(name="Nani", place={"lat": 17.38, "lon": 78.48}, carer_token=CARER,
                       age="older", heat_limit_c=None, utc_offset_min=330, checkin_hour=10,
                       wait_hours=2, every_day=True, mode="call")
    sent = []
    send = lambda token, title, body, data, high=False: sent.append((token, title, body)) or "ok"
    t = datetime(2026, 5, 1, 5, 0, tzinfo=timezone.utc)  # 10:30 AM IST
    watch.run(send=send, now_utc=t, risk=lambda p: {"level": "green", "text": "", "actions": []})
    assert sent == []
    watch.run(send=send, now_utc=t, risk=lambda p: {"level": "red", "text": "Feels 46°.",
                                                    "actions": ["Stay in the coolest room"]})
    assert sent[0][0] == CARER and sent[0][1] == "Call Nani today"
    assert "fan" in sent[0][2].lower() and "coolest room" in sent[0][2]


def test_new_invite_unlinks_old_phone_and_limits():
    c = TestClient(app)
    r = _add(c).json()
    j = watch_store.join(r["person"]["invite_code"], ELDER, None)
    assert j and j["elder_token"] == ELDER
    n = c.post(f"/watch/people/{r['person']['id']}/invite", json={"key": r["carer_key"]}).json()
    assert n["person"]["invite_code"] and not n["person"]["linked"]
    for i in range(watch_store.MAX_PER_CARER - 1):
        assert _add(c, name=f"P{i}").status_code == 200
    assert _add(c, name="Too many").status_code == 409
    assert c.post("/watch/join", json={"code": "ZZZZZZ"}).status_code == 404
    lv = c.get("/watch/levels", params={"country_code": "IN"}).json()
    assert [x["name"] for x in lv["levels"]] == ["Yellow", "Orange", "Red"]


# ------------------------------------------------------------ rider mode

def test_rider_shifts_heat_lightning_flood():
    from wavewarn.heatwave import ride
    from wavewarn.heatwave.heat_profile import HeatLimit

    d0 = day(DATES[0], hot(44, 30), codes={19: 95, 20: 65, 21: 65})
    out = ride.build(forecast={"days": [d0, day(DATES[1], [22] * 24)]}, today=DATES[0],
                     limit_for_day=lambda i, h: HeatLimit(limit_c=38, base_c=39))
    lunch, dinner = out["days"][0]["shifts"]
    assert lunch["name"] == "Lunch" and lunch["status"] == "avoid"
    assert "Feels up to 42" in lunch["summary"] and "30 minutes" in lunch["breaks"]
    assert dinner["name"] == "Dinner" and dinner["status"] == "avoid"
    assert "Lightning 7 PM" in dinner["summary"] and "Heavy rain 8 PM" in dinner["summary"]
    assert any("Raincoat" in k for k in out["days"][0]["kit"])
    assert out["days"][1]["status"] == "ok"
    assert ride.parse_shifts("bad,9-12") == [(9, 12)]
    assert ride.parse_shifts("") == [(11, 15), (18, 23)]


# ------------------------------------------------------------ cool places

def test_cool_places_parse_and_pick():
    from wavewarn.utils import cool_places

    data = {"elements": [
        {"type": "node", "id": 1, "lat": 17.39, "lon": 78.48, "tags": {"amenity": "hospital", "name": "City Hospital"}},
        {"type": "way", "id": 2, "center": {"lat": 17.381, "lon": 78.481}, "tags": {"leisure": "park", "name": "Lake Park"}},
        {"type": "node", "id": 3, "lat": 17.3801, "lon": 78.4801, "tags": {"amenity": "drinking_water"}},
        {"type": "node", "id": 4, "lat": 17.38, "lon": 78.48, "tags": {"amenity": "bench"}},
    ] + [{"type": "node", "id": 10 + i, "lat": 17.38 + i / 1e4, "lon": 78.48,
          "tags": {"amenity": "drinking_water"}} for i in range(10)]}
    ps = cool_places.parse(data, 17.38, 78.48)
    assert {p["kind"] for p in ps} == {"hospital", "shade", "water"}
    picked = cool_places.pick(ps, per_kind=3)
    assert sum(p["kind"] == "water" for p in picked) == 3
    assert any(p["name"] == "City Hospital" for p in picked)
    assert picked == sorted(picked, key=lambda p: p["distance_m"])


def test_cool_places_route(monkeypatch):
    from wavewarn.utils import cool_places

    monkeypatch.setattr(cool_places, "fetch", lambda *a, **k: [
        {"kind": "hospital", "kind_label": "Hospital or clinic", "name": "H", "lat": 1, "lon": 1,
         "distance_m": 900}])
    r = TestClient(app).get("/places/cool", params={"latitude": 1, "longitude": 1,
                                                     "country_code": "US"})
    assert r.status_code == 200 and r.json()["places"][0]["name"] == "H"
    assert r.json()["emergency_number"] == "911"

    def boom(*a, **k):
        raise RuntimeError("down")
    monkeypatch.setattr(cool_places, "fetch", boom)
    assert TestClient(app).get("/places/cool", params={"latitude": 1, "longitude": 1}).status_code == 503


def test_cool_places_tries_next_mirror(monkeypatch):
    import httpx
    from wavewarn.utils import cool_places
    cool_places._cache.clear()
    monkeypatch.delenv("OVERPASS_URL", raising=False)
    seen = []

    def handler(req):
        seen.append(str(req.url))
        if "private.coffee" in str(req.url):
            raise httpx.ConnectError("blocked")
        return httpx.Response(200, json={"elements": [
            {"type": "node", "id": 1, "lat": 13.0, "lon": 77.59,
             "tags": {"amenity": "hospital", "name": "City Hospital"}}]})

    c = httpx.Client(transport=httpx.MockTransport(handler))
    out = cool_places.fetch(13.0, 77.59, 3000, client=c)
    assert out and out[0]["name"] == "City Hospital"
    assert len(seen) == 2 and "kumi" in seen[1]


def test_heat_map_grid_and_route(monkeypatch):
    import io
    import httpx
    from PIL import Image
    from fastapi.testclient import TestClient
    from wavewarn.main import app
    from wavewarn.utils import heat_map

    heat_map._tiles.clear()
    assert heat_map.index_to_c(0) is None
    assert heat_map.index_to_c(175) == round(303.8 + 0.3 - 273.15, 1)

    def tile_png(fill):
        im = Image.new("P", (256, 256), fill)
        im.putpalette([i % 256 for i in range(768)])
        for x in (range(0, 256, 3) if fill else ()):  # hot stripes, wherever the place falls
            for y in range(256):
                im.putpixel((x, y), 200)
        b = io.BytesIO()
        im.save(b, "PNG")
        return b.getvalue()

    def handler(req):
        if "Aqua" in str(req.url):
            return httpx.Response(200, content=tile_png(0))  # all cloud: no data
        return httpx.Response(200, content=tile_png(170))

    c = httpx.Client(transport=httpx.MockTransport(handler))
    g = heat_map.grid(13.0, 77.59, 8.0, client=c)
    assert g["layer"].startswith("MODIS_Terra")
    assert g["min_c"] < g["max_c"] and g["cells"]
    assert g["hottest"][0]["c"] == heat_map.index_to_c(200)
    assert "words" in g

    monkeypatch.setattr(heat_map, "grid", lambda *a, **k: {"cells": [], "note": "x"})
    r = TestClient(app).get("/places/heatmap", params={"latitude": 13.0, "longitude": 77.59})
    assert r.status_code == 200 and r.json()["note"] == "x"


def _wx_day(date, t, code=1, prob=0, wind=5):
    d = day(date, [t] * 24, code=code, prob=prob)
    for h in d["hourly"]:
        h["weather"]["wind_speed_kmh"] = wind
    return d


def test_rider_every_condition():
    from wavewarn.heatwave import ride
    from wavewarn.heatwave.heat_profile import HeatLimit

    lim = lambda i, h: HeatLimit(limit_c=38, base_c=39)

    def run(d):
        return ride.build(forecast={"days": [d]}, today=DATES[0], limit_for_day=lim)["days"][0]

    cold = run(_wx_day(DATES[0], 2))
    assert cold["status"] == "avoid"
    assert "as cold as" in cold["shifts"][0]["summary"]
    assert "Warm up indoors" in cold["shifts"][0]["breaks"]          # not shade breaks
    assert not any("ORS" in k for k in cold["kit"]) and any("gloves" in k for k in cold["kit"])
    # 8 degrees on a still day still feels cold at riding speed
    assert run(_wx_day(DATES[0], 8))["status"] == "care"
    # rain by chance alone (code says only cloud)
    wet = run(_wx_day(DATES[0], 25, code=3, prob=85))
    assert wet["status"] == "care" and "Rain" in wet["shifts"][0]["summary"]
    snow = run(_wx_day(DATES[0], -1, code=73, prob=90))
    assert snow["status"] == "avoid" and "Snow" in snow["shifts"][0]["summary"]
    ice = run(_wx_day(DATES[0], 0, code=67, prob=90))
    assert "Freezing rain" in ice["shifts"][0]["summary"]
    assert run(_wx_day(DATES[0], 25, wind=55))["status"] == "care"
    assert "Fog" in run(_wx_day(DATES[0], 15, code=45))["shifts"][0]["summary"]
    assert run(_wx_day(DATES[0], 24))["status"] == "ok"


def test_snow_and_wind_alerts():
    from wavewarn.heatwave import alert_engine as ae

    kinds = lambda d: {a.kind: a.level for a in ae._rain_alerts([d], "k", DATES[0])}
    assert kinds(_wx_day(DATES[0], -1, code=73, prob=90)) == {"snow": "orange"}
    k = kinds(_wx_day(DATES[0], 0, code=67, prob=90))
    assert k == {"snow": "red"}
    assert kinds(_wx_day(DATES[0], 20, wind=62)) == {"wind": "orange"}
    assert kinds(_wx_day(DATES[0], 20)) == {}
    from wavewarn.heatwave.actions import actions_for
    assert actions_for("snow", "orange") and actions_for("wind", "red")


def test_personal_cold_limit():
    from wavewarn.heatwave import ride, safe_hours
    from wavewarn.heatwave.heat_profile import compute_limit, compute_cold_limit
    from wavewarn.heatwave.briefing import _today_rows

    base = compute_cold_limit()
    assert base.limit_c == 10 and not base.asked
    chennai_older = compute_cold_limit(age="older", cold_used_to="warm", warmth="none",
                                       cold_tolerance="low")
    assert chennai_older.limit_c == 18 and chennai_older.asked   # capped
    kashmir = compute_cold_limit(cold_used_to="very_cold", warmth="heater", cold_tolerance="high")
    assert kashmir.limit_c == 3
    lim = compute_limit(age="older", cold_used_to="warm", warmth="none")
    assert lim.cold.limit_c == 18 and lim.to_dict()["cold"]["limit_c"] == 18
    # 14 degrees: fine for most, cold for someone with a high cold limit
    row = _today_rows(_wx_day(DATES[0], 14))[12]
    assert safe_hours.judge_hour(row, compute_limit()).kind == "ok"
    h = safe_hours.judge_hour(row, lim)
    assert h.kind == "care" and any("cold limit" in r for r in h.reasons)
    # rider with a high cold limit gets cold advice at 14 degrees
    out = ride.build(forecast={"days": [_wx_day(DATES[0], 14)]}, today=DATES[0],
                     limit_for_day=lambda i, hi: lim)["days"][0]
    assert out["status"] in ("care", "avoid") and any("gloves" in k for k in out["kit"])


def test_personal_cold_alert():
    from wavewarn.heatwave import alert_engine as ae

    d = _wx_day(DATES[0], 9)
    al = ae._personal_cold_alerts([d], 14, "k", DATES[0])
    assert al and al[0].kind == "personal_cold" and "cold limit is 14" in al[0].body
    assert ae._personal_cold_alerts([d], 8, "k", DATES[0]) == []
