"""IMD-style heatwave rules, climatology normals and the daily route (offline)."""
import datetime as dt
import math

import pytest
from fastapi.testclient import TestClient

from wavewarn.heatwave import climatology
from wavewarn.heatwave.imd_heatwave import (
    alert_level,
    classify_day_imd,
    classify_day_percentile,
    find_spells,
)


# --- day rules ---------------------------------------------------------------

@pytest.mark.parametrize(
    "tmax,normal,region,status,basis",
    [
        (39.9, 33.0, "plains", "none", None),          # below 40 C plains threshold
        (40.0, 35.5, "plains", "heatwave", "departure"),  # +4.5 exactly
        (42.0, 35.6, "plains", "heatwave", "departure"),  # +6.4 is still heatwave
        (42.0, 35.5, "plains", "severe_heatwave", "departure"),  # +6.5
        (44.0, 41.0, "plains", "none", None),          # hot but normal for the place
        (45.0, 43.0, "plains", "heatwave", "absolute"),   # 45 C regardless of normal
        (47.0, 46.0, "plains", "severe_heatwave", "absolute"),
        (37.0, 32.5, "coastal", "heatwave", "departure"),  # coastal 37 C threshold
        (36.9, 30.0, "coastal", "none", None),
        (46.0, 44.0, "coastal", "none", None),         # absolute path is plains-only
        (30.0, 25.5, "hilly", "heatwave", "departure"),
        (29.9, 20.0, "hilly", "none", None),
    ],
)
def test_imd_day_rules(tmax, normal, region, status, basis):
    d = classify_day_imd(tmax, normal, region_type=region)
    assert d.status == status
    assert d.basis == basis


def test_absolute_path_without_normals():
    assert classify_day_imd(45.5, None).status == "heatwave"
    assert classify_day_imd(47.2, None).status == "severe_heatwave"
    # Eligible but no normal to compare: unknown, never "none" (= safe).
    assert classify_day_imd(42.0, None).status == "unknown"
    assert classify_day_imd(None, 35.0).status == "unknown"


def test_unknown_region_defaults_to_plains():
    assert classify_day_imd(40.0, 35.0, region_type="desert").threshold_c == 40.0


def test_warm_night_flag():
    d = classify_day_imd(41.0, 39.0, tmin=31.0, normal_min=26.0)
    assert d.warm_night == "warm_night"  # +5.0
    d = classify_day_imd(41.0, 39.0, tmin=33.0, normal_min=26.0)
    assert d.warm_night == "very_warm_night"  # +7.0
    d = classify_day_imd(38.0, 33.0, tmin=33.0, normal_min=26.0)
    assert d.warm_night is None  # day below threshold


def test_percentile_rule():
    assert classify_day_percentile(36.0, 31.0, 35.0).status == "heatwave"
    assert classify_day_percentile(34.9, 31.0, 35.0).status == "none"
    assert classify_day_percentile(36.0, None, None).status == "unknown"


# --- spells and alert level ---------------------------------------------------

def _days(statuses):
    return [
        {"date": f"2026-05-{i + 1:02d}", "max_temperature_c": 44.0,
         "heatwave": {"status": s, "departure_c": 5.0}}
        for i, s in enumerate(statuses)
    ]


def test_spells_need_min_days():
    days = _days(["heatwave", "none", "heatwave", "severe_heatwave", "none"])
    spells = find_spells(days, 2)
    assert len(spells) == 1
    assert spells[0]["start_date"] == "2026-05-03"
    assert spells[0]["category"] == "severe_heatwave"


@pytest.mark.parametrize(
    "statuses,level",
    [
        (["none"] * 5, "green"),
        (["heatwave", "none", "none"], "yellow"),
        (["none", "unknown"], "green"),
        (["heatwave", "heatwave", "none"], "yellow"),
        (["heatwave"] * 4, "orange"),
        (["severe_heatwave"] * 2, "orange"),
        (["severe_heatwave"] * 3, "red"),
        (["heatwave"] * 7, "red"),
    ],
)
def test_alert_level(statuses, level):
    assert alert_level(_days(statuses))["level"] == level


def test_day_levels_take_the_run_colour():
    from wavewarn.heatwave.imd_heatwave import day_alert_levels
    lv = day_alert_levels(_days(["none", "heatwave", "heatwave", "heatwave", "heatwave", "unknown"]))
    assert [x["level"] for x in lv] == ["green", "orange", "orange", "orange", "orange", "unknown"]
    assert lv[1]["action"] == "Be prepared"


# --- climatology ----------------------------------------------------------------

def _synthetic_archive(peak=40.0, years=range(1981, 2011)):
    dates, tmax, tmin = [], [], []
    for y in years:
        d = dt.date(y, 1, 1)
        while d.year == y:
            n = d.timetuple().tm_yday
            seasonal = math.cos((n - 135) / 365 * 2 * math.pi)  # peak mid-May
            jitter = ((y * 7 + n) % 5) - 2  # -2..+2, deterministic
            dates.append(d.isoformat())
            tmax.append(peak - 10 + 10 * seasonal + jitter)
            tmin.append(peak - 20 + 8 * seasonal + jitter)
            d += dt.timedelta(days=1)
    return dates, tmax, tmin


def test_compute_normals_seasonal_shape():
    n = climatology.compute_normals(*_synthetic_archive(), latitude=28.5, longitude=77.25)
    assert n is not None and len(n.by_doy) == 365
    may = n.for_date("2026-05-15")
    jan = n.for_date("2026-01-15")
    assert 39.0 < may.tmax_mean_c < 40.5
    assert jan.tmax_mean_c < may.tmax_mean_c - 10
    assert may.tmax_p90_c > may.tmax_mean_c
    # 29 Feb uses the 28 Feb normal
    assert n.for_date("2024-02-29") == n.for_date("2026-02-28")


def test_compute_normals_rejects_too_little_data():
    assert climatology.compute_normals(["2000-01-01"], [30.0], [20.0], latitude=0, longitude=0) is None


def test_get_normals_disk_cache(tmp_path, monkeypatch):
    monkeypatch.setenv("WAVEWARN_CACHE_DIR", str(tmp_path))
    climatology._mem.clear()
    calls = []

    def fake_fetch(lat, lon, timeout=60.0):
        calls.append((lat, lon))
        d, hi, lo = _synthetic_archive()
        return {"daily": {"time": d, "temperature_2m_max": hi, "temperature_2m_min": lo}}

    monkeypatch.setattr(climatology, "fetch_archive_daily", fake_fetch)
    a = climatology.get_normals(28.61, 77.21)
    climatology._mem.clear()
    b = climatology.get_normals(28.62, 77.20)  # same 0.25 cell, served from disk
    assert a is not None and b is not None
    assert calls == [(28.5, 77.25)]
    assert a.for_date("2026-05-15") == b.for_date("2026-05-15")


def test_get_normals_failure_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("WAVEWARN_CACHE_DIR", str(tmp_path))
    climatology._mem.clear()

    def boom(*a, **k):
        raise RuntimeError("offline")

    monkeypatch.setattr(climatology, "fetch_archive_daily", boom)
    assert climatology.get_normals(10.0, 10.0) is None


# --- route ---------------------------------------------------------------------

def _weather(daily_max, rh=30):
    """Hourly series whose daily max equals daily_max[i]."""
    start = dt.datetime.combine(dt.date.today(), dt.time())
    t, h, w, sw, times = [], [], [], [], []
    for i, peak in enumerate(daily_max):
        for hr in range(24):
            frac = max(0.0, math.sin((hr - 6) / 24 * 2 * math.pi))
            t.append(round(peak - 12 + 12 * frac, 1))
            h.append(rh)
            w.append(8.0)
            sw.append(0.0)
            times.append((start + dt.timedelta(days=i, hours=hr)).strftime("%Y-%m-%dT%H:00"))
    return {"provider": "openmeteo", "timezone": "Asia/Kolkata", "utc_offset_seconds": 19800,
            "hourly": {"time": times, "temperature_2m": t, "relative_humidity_2m": h,
                       "wind_speed_10m": w, "shortwave_radiation": sw}}


class _FlatNormals:
    source = "test"
    base_period = "1981-2010"
    latitude = 28.5
    longitude = 77.25

    def __init__(self, tmax, tmin, p90):
        self._d = climatology.DayNormal(tmax, tmin, p90, 450)

    def for_date(self, _):
        return self._d


@pytest.fixture
def client(monkeypatch):
    import wavewarn.routes.heatwave_analysis as hw
    from wavewarn.main import app

    monkeypatch.setattr(hw, "get_cached_official_alerts_for_location", lambda **k: (None, False))
    monkeypatch.setattr(hw, "get_official_alerts_for_location",
                        lambda **k: (_ for _ in ()).throw(RuntimeError("offline")))
    monkeypatch.setattr(hw, "_schedule_official_refresh", lambda *a, **k: False)
    return hw, TestClient(app)


def _call(client, hw, monkeypatch, daily_max, normals, cc="IN", **extra):
    monkeypatch.setattr(hw, "get_weather_hourly", lambda lat, lon, days=5, **k: _weather(daily_max))
    monkeypatch.setattr(hw.climatology, "get_normals", lambda lat, lon: normals)
    params = dict(latitude=28.61, longitude=77.21, days=len(daily_max), **extra)
    if cc:
        params["country_code"] = cc
    r = client.get("/heatwave/analysis/daily", params=params)
    assert r.status_code == 200, r.text
    return r.json()


def test_route_india_two_day_heatwave(client, monkeypatch):
    hw, c = client
    js = _call(c, hw, monkeypatch, [38, 41, 43, 39, 38], _FlatNormals(36.0, 26.0, 39.0))
    days = js["daily"]
    assert [d["heatwave"]["status"] for d in days] == [
        "none", "heatwave", "severe_heatwave", "none", "none"]
    assert js["model"]["rule"] == "imd_style"
    assert js["model"]["minimum_consecutive_days"] == 2
    assert js["model"]["region_type"] == "plains"
    assert js["model"]["region_type_assumed"] is True
    assert js["heatwave_active"] is True
    assert js["primary_span"]["category"] == "severe_heatwave"
    assert js["heatwave"]["status"] == "upcoming"
    assert js["heatwave"]["alert"]["level"] == "yellow"
    assert [d["alert"]["level"] for d in days] == ["green", "yellow", "yellow", "green", "green"]
    assert "heat_stress_candidate" in days[0]
    assert "heat_stress" in js


def test_route_bengaluru_style_no_heatwave(client, monkeypatch):
    """Warm but under 40 C on the plains: never a heatwave (correct, not a bug)."""
    hw, c = client
    js = _call(c, hw, monkeypatch, [36, 37, 37, 36], _FlatNormals(30.0, 20.0, 33.0))
    assert js["heatwave_active"] is False
    assert js["heatwave"]["status"] == "none"
    assert js["heatwave"]["alert"]["level"] == "green"


def test_route_hilly_region(client, monkeypatch):
    hw, c = client
    js = _call(c, hw, monkeypatch, [31, 32, 25], _FlatNormals(26.0, 15.0, 29.0), region_type="hilly")
    assert js["model"]["region_type"] == "hilly"
    assert js["model"]["region_type_assumed"] is False
    assert js["heatwave_active"] is True


def test_route_india_without_normals_uses_absolute_only(client, monkeypatch):
    hw, c = client
    js = _call(c, hw, monkeypatch, [46, 46, 40], None)
    assert js["model"]["rule"] == "imd_style_absolute_only"
    assert js["model"]["normals"]["data_status"] == "missing"
    assert [d["heatwave"]["status"] for d in js["daily"]] == ["heatwave", "heatwave", "unknown"]


def test_route_outside_india_percentile(client, monkeypatch):
    hw, c = client
    js = _call(c, hw, monkeypatch, [31, 32, 33, 25], _FlatNormals(26.0, 15.0, 30.0), cc="GB")
    assert js["model"]["rule"] == "percentile_p90"
    assert js["model"]["minimum_consecutive_days"] == 3
    assert js["heatwave_active"] is True


def test_normals_rate_limit_cooldown(monkeypatch, tmp_path):
    from wavewarn.heatwave import climatology as cl
    monkeypatch.setenv("WAVEWARN_CACHE_DIR", str(tmp_path))
    calls = []

    def limited(*a, **k):
        calls.append(1)
        raise cl.RateLimited(61)

    monkeypatch.setattr(cl, "fetch_archive_daily", limited)
    monkeypatch.setattr(cl, "_mem", {})
    monkeypatch.setattr(cl, "_failed", {})
    assert cl.get_normals(10.0, 70.0) is None
    assert cl.get_normals(10.0, 70.0) is None  # cooldown: no second call
    assert len(calls) == 1
