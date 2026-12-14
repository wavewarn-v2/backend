from fastapi import FastAPI
from fastapi.testclient import TestClient

from wavewarn.middleware.access import (
    AccessMiddleware, AccessSettings, TokenBuckets, describe, parse_keys,
)
from wavewarn.tools.make_api_key import make

APP_KEY = "ww_app_key_0123456789abcdef"
PARTNER_KEY = "ww_partner_key_0123456789ab"


class Clock:
    def __init__(self):
        self.t = 1000.0

    def __call__(self):
        return self.t


def build(clock=None, **kw):
    app = FastAPI()

    @app.get("/health")
    def health():
        return {"ok": True}

    @app.get("/data")
    def data():
        return {"ok": True}

    settings = AccessSettings(
        keys={APP_KEY: "app", PARTNER_KEY: "partner"}, **kw)
    app.add_middleware(AccessMiddleware, settings=settings, clock=clock or Clock())
    return TestClient(app)


def test_parse_keys_names_and_short_keys():
    keys = parse_keys(f"app:{APP_KEY}, {PARTNER_KEY} ,bad:short")
    assert keys == {APP_KEY: "app", PARTNER_KEY: "key2"}
    assert parse_keys("") == {} and parse_keys(None) == {}


def test_made_keys_parse():
    pair = make("School Pilot")
    name, key = pair.split(":", 1)
    assert name == "school-pilot" and key.startswith("ww_")
    assert parse_keys(pair) == {key: "school-pilot"}


def test_keys_optional_by_default():
    c = build()
    assert c.get("/data").status_code == 200
    r = c.get("/data", headers={"X-API-Key": APP_KEY})
    assert r.status_code == 200
    assert r.headers["x-ratelimit-limit"] == "600"


def test_wrong_key_is_refused():
    c = build()
    r = c.get("/data", headers={"X-API-Key": "nope"})
    assert r.status_code == 401


def test_required_mode():
    c = build(key_required=True)
    assert c.get("/data").status_code == 401
    assert c.get("/data", headers={"X-API-Key": APP_KEY}).status_code == 200
    assert c.get(f"/data?api_key={PARTNER_KEY}").status_code == 200
    # Health checks (UptimeRobot, Render) never need a key.
    assert c.get("/health").status_code == 200


def test_anonymous_limit_then_refill():
    clock = Clock()
    c = build(clock=clock, anon_per_min=3)
    assert [c.get("/data").status_code for _ in range(3)] == [200, 200, 200]
    r = c.get("/data")
    assert r.status_code == 429
    assert r.json()["retry_after"] == 20 and r.headers["retry-after"] == "20"
    clock.t += 20
    assert c.get("/data").status_code == 200


def test_limits_are_per_ip_and_per_key():
    c = build(anon_per_min=1, key_per_min=2)
    a = {"X-Forwarded-For": "1.1.1.1"}
    b = {"X-Forwarded-For": "2.2.2.2, 10.0.0.1"}
    assert c.get("/data", headers=a).status_code == 200
    assert c.get("/data", headers=a).status_code == 429
    assert c.get("/data", headers=b).status_code == 200  # another IP
    # The shared app key counts per IP, so one phone cannot block the others.
    k = {"X-API-Key": APP_KEY}
    assert [c.get("/data", headers={**a, **k}).status_code for _ in range(3)] == [200, 200, 429]
    assert c.get("/data", headers={**b, **k}).status_code == 200


def test_health_and_preflight_not_limited():
    c = build(anon_per_min=1)
    assert all(c.get("/health").status_code == 200 for _ in range(5))
    c.get("/data")
    r = c.options("/data")
    assert r.status_code != 429


def test_zero_disables_limit():
    c = build(anon_per_min=0)
    assert all(c.get("/data").status_code == 200 for _ in range(50))


def test_bucket_prunes_idle_entries():
    clock = Clock()
    b = TokenBuckets(clock=clock, max_entries=2)
    for i in range(3):
        b.take(f"ip:{i}", 10)
    clock.t += 601
    b.take("ip:new", 10)
    assert set(b._b) == {"ip:new"}


def test_describe_never_prints_keys():
    s = AccessSettings(keys={APP_KEY: "app"})
    line = describe(s)
    assert "app" in line and APP_KEY not in line


def test_main_app_has_access_middleware():
    from wavewarn.main import app
    assert any(m.cls is AccessMiddleware for m in app.user_middleware)
