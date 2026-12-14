from datetime import datetime, timedelta, timezone

from wavewarn.utils import metno_weather_client as mn


def _entry(t, temp, symbol, step="next_1_hours", pop=0.0):
    return {
        "time": t.strftime("%Y-%m-%dT%H:%M:%SZ"),
        "data": {
            "instant": {"details": {
                "air_temperature": temp, "relative_humidity": 40.0,
                "wind_speed": 2.0, "cloud_area_fraction": 10.0,
                "ultraviolet_index_clear_sky": 1.0}},
            step: {"summary": {"symbol_code": symbol},
                   "details": {"probability_of_precipitation": pop}},
        },
    }


def _payload(days=9):
    now = datetime.now(timezone.utc).replace(minute=0, second=0, microsecond=0)
    series = [_entry(now + timedelta(hours=i), 20.0 + i % 5, "clearsky_day")
              for i in range(60)]
    t = now + timedelta(hours=60)
    while t < now + timedelta(days=days):
        series.append(_entry(t, 30.0, "rain", "next_6_hours", 40.0))
        t += timedelta(hours=6)
    return {"properties": {"timeseries": series}}


def test_ten_day_shape_with_6_hourly_part_filled():
    out = mn.normalize(_payload(), 28.61, 77.21, 10)
    h = out["hourly"]
    assert out["utc_offset_seconds"] == 19800
    n = len(h["time"])
    assert n >= 8 * 24 and n <= 10 * 24
    assert all(len(v) == n for v in h.values())
    # no gaps after the first real hour
    first = 0
    assert all(x is not None for x in h["temperature_2m"])
    assert 63 in h["weather_code"] and 0 in h["weather_code"]
    assert h["wind_speed_10m"][first] == 7.2
    assert h["apparent_temperature"][first] is not None


def test_days_limit():
    out = mn.normalize(_payload(), 28.61, 77.21, 3)
    t = out["hourly"]["time"]
    assert t[-1].endswith("T23:00") and len(t) <= 72 and len({x[:10] for x in t}) == 3


def test_offsets_and_symbols():
    assert mn.utc_offset_seconds(28.6, 77.2) == 19800
    assert mn.utc_offset_seconds(27.7, 85.3) == 20700
    assert mn.utc_offset_seconds(23.8, 90.4) == 21600
    assert mn.utc_offset_seconds(51.5, -0.1) == 0
    assert mn.wmo_from_symbol("partlycloudy_night") == 2
    assert mn.wmo_from_symbol("heavyrainandthunder") == 95
    assert mn.wmo_from_symbol("lightrainshowers_day") == 80
    assert mn.wmo_from_symbol(None) is None


def test_user_agent_has_contact(monkeypatch):
    monkeypatch.setenv("WAVEWARN_CONTACT_EMAIL", "a@b.c")
    assert "WaveWarn" in mn._user_agent() and "a@b.c" in mn._user_agent()
