"""Firebase push: registration, the server-side check run, quiet hours, FCM message."""

import base64
import json
from datetime import datetime, timezone

import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi.testclient import TestClient

from wavewarn.heatwave import push_runner
from wavewarn.main import app
from wavewarn.utils import fcm, push_store

TOKEN = "t" * 40


def _fake_sa():
    k = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    pem = k.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8,
                          serialization.NoEncryption()).decode()
    return {"type": "service_account", "project_id": "demo", "client_email": "x@demo.iam.gserviceaccount.com",
            "private_key": pem, "token_uri": "https://oauth2.googleapis.com/token"}


@pytest.fixture(autouse=True)
def _store(tmp_path, monkeypatch):
    monkeypatch.delenv("WAVEWARN_DB_URL", raising=False)
    monkeypatch.setenv("WAVEWARN_PUSH_DB", str(tmp_path / "push.sqlite3"))
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", json.dumps(_fake_sa()))
    monkeypatch.setenv("ADMIN_TOKEN", "admin-secret")


def _register(c, **kw):
    body = {"token": TOKEN, "platform": "android", "persona": "outdoor_worker",
            "utc_offset_min": 330,
            "places": [{"name": "Delhi", "lat": 28.61, "lon": 77.21, "country_code": "IN"},
                       {"name": "Office", "lat": 28.612, "lon": 77.209, "country_code": "IN"}]}
    body.update(kw)
    return c.post("/push/register", json=body)


def test_service_account_can_be_base64(monkeypatch):
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON",
                       base64.b64encode(json.dumps(_fake_sa()).encode()).decode())
    assert fcm.configured()
    monkeypatch.setenv("FIREBASE_SERVICE_ACCOUNT_JSON", "nonsense")
    assert not fcm.configured()


def test_register_and_validation():
    c = TestClient(app)
    r = _register(c)
    assert r.status_code == 200 and r.json()["places"] == 2
    dev = push_store.list_devices()[0]
    assert dev["persona"] == "outdoor_worker" and dev["places"][0]["country_code"] == "IN"
    assert _register(c, persona="pilot").status_code == 422
    assert _register(c, token="short").status_code == 422
    assert _register(c, places=[{"lat": 99, "lon": 0}]).status_code == 422
    # re-register updates, not duplicates
    _register(c, persona="student")
    assert len(push_store.list_devices()) == 1 and push_store.list_devices()[0]["persona"] == "student"
    assert c.post("/push/unregister", json={"token": TOKEN}).status_code == 200
    assert push_store.list_devices() == []


def test_register_refused_without_fcm(monkeypatch):
    monkeypatch.delenv("FIREBASE_SERVICE_ACCOUNT_JSON")
    assert _register(TestClient(app)).status_code == 503


def test_admin_routes_need_token():
    c = TestClient(app)
    assert c.get("/push/status").status_code == 401
    r = c.get("/push/status", headers={"X-Admin-Token": "admin-secret"})
    assert r.status_code == 200 and r.json()["fcm_configured"] is True


def _alerts(*specs):
    return {"alerts": [{"id": i, "kind": "heatwave", "level": lv, "title": "Heatwave alert",
                        "body": "Rest in shade.", "priority": pr} for i, lv, pr in specs]}


def test_run_sends_new_alerts_once_and_shares_checks():
    _register(TestClient(app))
    checks, sent = [], []

    def check(lat, lon, persona, cc):
        checks.append((lat, lon, persona, cc))
        return _alerts(("a1", "orange", "normal"), ("a2", "red", "high"))

    def send(token, title, body, data, high=False):
        sent.append((title, data["alert_id"], high))
        return "ok"

    noon_ist = datetime(2026, 5, 1, 6, 30, tzinfo=timezone.utc)
    s = push_runner.run_once(check=check, send=send, now_utc=noon_ist)
    # both places round to the same cell -> one check
    assert len(checks) == 1 and checks[0][2] == "outdoor_worker"
    assert s["sent"] == 2 and sent[0][0] == "Delhi: Heatwave alert" and sent[1][2] is True
    s = push_runner.run_once(check=check, send=send, now_utc=noon_ist)
    assert s["sent"] == 0  # already sent


def test_quiet_hours_hold_normal_alerts():
    _register(TestClient(app))
    sent = []
    night_ist = datetime(2026, 5, 1, 18, 30, tzinfo=timezone.utc)  # midnight IST
    s = push_runner.run_once(check=lambda *a: _alerts(("n", "orange", "normal"), ("h", "red", "high")),
                             send=lambda t, ti, b, d, high=False: sent.append(d["alert_id"]) or "ok",
                             now_utc=night_ist)
    assert sent == ["h"] and s["held_quiet"] >= 1


def test_dead_token_is_removed():
    _register(TestClient(app))
    s = push_runner.run_once(check=lambda *a: _alerts(("a", "orange", "high")),
                             send=lambda *a, **k: "unregistered",
                             now_utc=datetime(2026, 5, 1, 6, tzinfo=timezone.utc))
    assert s["removed"] == 1 and push_store.list_devices() == []


def test_failed_check_does_not_stop_the_run():
    _register(TestClient(app))

    def check(*a):
        raise RuntimeError("weather down")

    s = push_runner.run_once(check=check, send=lambda *a, **k: "ok",
                             now_utc=datetime(2026, 5, 1, 6, tzinfo=timezone.utc))
    assert s["errors"] == 1 and s["sent"] == 0


def test_fcm_message_shape():
    m = fcm.build_message(TOKEN, "Delhi: Heatwave", "Rest.", {"alert_id": "x", "n": None}, high=True)["message"]
    assert m["token"] == TOKEN and m["data"] == {"alert_id": "x"}
    assert m["android"]["notification"]["channel_id"] == "heat_alerts"
    assert m["apns"]["payload"]["aps"]["interruption-level"] == "time-sensitive"


def test_fcm_send_statuses(monkeypatch):
    monkeypatch.setattr(fcm, "_access_token", lambda: "tok")
    monkeypatch.setattr(fcm, "_project_id", "demo")
    monkeypatch.setattr(fcm.time, "sleep", lambda s: None)

    class C:
        def __init__(self, codes): self.codes = list(codes); self.urls = []
        def post(self, url, json=None, headers=None):
            self.urls.append(url)
            code = self.codes.pop(0)
            return type("R", (), {"status_code": code, "text": "UNREGISTERED" if code == 404 else ""})()

    assert fcm.send(TOKEN, "t", "b", {}, client=C([200])) == "ok"
    assert fcm.send(TOKEN, "t", "b", {}, client=C([404])) == "unregistered"
    c = C([503, 200])
    assert fcm.send(TOKEN, "t", "b", {}, client=c) == "ok" and len(c.urls) == 2
    assert c.urls[0] == "https://fcm.googleapis.com/v1/projects/demo/messages:send"


PG_URL = __import__("os").getenv("WAVEWARN_TEST_PG_URL")


@pytest.mark.skipif(not PG_URL, reason="set WAVEWARN_TEST_PG_URL to run")
def test_store_on_postgres(monkeypatch):
    monkeypatch.setenv("WAVEWARN_DB_URL", PG_URL)
    con = push_store.connect()
    con.execute("DROP TABLE IF EXISTS push_devices")
    con.execute("DROP TABLE IF EXISTS push_sent")
    con.commit()
    con.close()
    push_store.upsert_device(TOKEN, "ios", "general", 330, [{"name": "A", "lat": 1, "lon": 2}])
    push_store.upsert_device(TOKEN, "ios", "student", 330, [{"name": "A", "lat": 1, "lon": 2}])
    assert [d["persona"] for d in push_store.list_devices()] == ["student"]
    push_store.mark_sent(TOKEN, "x")
    push_store.mark_sent(TOKEN, "x")
    assert push_store.sent_ids(TOKEN) == {"x"}
    push_store.prune()
    assert push_store.counts() == {"devices": 1, "sent_records": 1}
    push_store.delete_device(TOKEN)
    assert push_store.counts()["devices"] == 0


def test_place_roles_choose_alerts():
    from wavewarn.utils.push_store import clean_places
    places = clean_places([{"lat": 1, "lon": 1, "role": "WORK"}, {"lat": 1, "lon": 1, "role": "x"},
                           {"lat": 1, "lon": 1}])
    assert [p["role"] for p in places] == ["work", None, None]
    w = push_runner.wanted
    assert w(None, "heat_stress") and w("here", "heatwave") and not w("here", "air_quality")
    assert w("work", "heat_stress") and not w("work", "warm_night")
    assert w("home", "warm_night") and w("home", "heat_stress")
    assert w("saved", "heatwave") and not w("saved", "air_quality")


def test_run_respects_roles():
    c = TestClient(app)
    _register(c, places=[{"name": "Office", "lat": 28.61, "lon": 77.21, "country_code": "IN",
                          "role": "saved"}])
    sent = []
    res = {"alerts": [{"id": "s1", "kind": "heat_stress", "level": "orange", "title": "t",
                       "body": "b", "priority": "normal"},
                      {"id": "h1", "kind": "heatwave", "level": "orange", "title": "t",
                       "body": "b", "priority": "normal"}]}
    push_runner.run_once(check=lambda *a: res,
                         send=lambda t, ti, b, d, high=False: sent.append(d["alert_id"]) or "ok",
                         now_utc=datetime(2026, 5, 1, 6, 30, tzinfo=timezone.utc))
    assert sent == ["h1"]


def test_morning_safe_hours_message_once_a_day():
    _register(TestClient(app), heat_limit_c=37, places=[
        {"name": "Delhi", "lat": 28.61, "lon": 77.21, "country_code": "IN", "role": "home"},
        {"name": "Agra", "lat": 27.18, "lon": 78.01, "country_code": "IN", "role": "saved"},
    ])
    # The limit is kept with each place (it used to be dropped).
    assert all(p["heat_limit_c"] == 37 for d in push_store.list_devices() for p in d["places"])
    sent, plans = [], []
    day = {"status": "avoid", "windows": [
        {"kind": "ok", "span": "5 AM–10 AM", "feels_max_c": 33},
        {"kind": "avoid", "span": "12 PM–5 PM", "feels_max_c": 44},
        {"kind": "ok", "span": "6 PM–10 PM", "feels_max_c": 34}]}

    def plan(lat, lon, cc, limit):
        plans.append((lat, lon, limit))
        return day

    def send(token, title, body, data, high=False):
        sent.append((title, body, data["kind"]))
        return "ok"

    seven_am_ist = datetime(2026, 5, 1, 1, 30, tzinfo=timezone.utc)
    s = push_runner.run_once(check=lambda *a, **k: {"alerts": []}, send=send,
                             now_utc=seven_am_ist, plan=plan)
    assert s["plans"] == 1 and len(plans) == 1 and plans[0][2] == 37  # home only, not saved
    assert sent == [("Delhi: Avoid being out 12 PM–5 PM",
                     "Feels up to 44° then. Safe: 5 AM–10 AM, 6 PM–10 PM.", "safe_hours")]
    # Same morning again: nothing new.
    s = push_runner.run_once(check=lambda *a, **k: {"alerts": []}, send=send,
                             now_utc=seven_am_ist, plan=plan)
    assert s["plans"] == 0
    # Midday: not the time for a morning plan.
    s = push_runner.run_once(check=lambda *a, **k: {"alerts": []}, send=send,
                             now_utc=datetime(2026, 5, 2, 7, 0, tzinfo=timezone.utc), plan=plan)
    assert s["plans"] == 0
    # A calm day sends nothing.
    day["status"] = "ok"
    s = push_runner.run_once(check=lambda *a, **k: {"alerts": []}, send=send,
                             now_utc=datetime(2026, 5, 3, 1, 30, tzinfo=timezone.utc), plan=plan)
    assert s["plans"] == 0
