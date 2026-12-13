#src/wavewarn/utils/openmeteo_weather_client.py
"""
Hourly forecast from Open-Meteo.

To keep the number of calls low (Open-Meteo's free tier rate-limits shared
cloud servers such as Render), every request fetches the full 10 days once
per ~1 km cell and hour and trims it to the days asked for. A 429 or server
error is retried twice with a short wait, and if Open-Meteo still fails the
last good forecast for that cell (up to 6 hours old) is used before giving
up, so the app keeps its 10 days instead of dropping to the ~48 h
OpenWeather fallback. OPEN_METEO_API_KEY switches to the paid host.
"""
import os
import time
from typing import Any, Dict, Tuple

import httpx

from . import openmeteo_gate

from .cache import wx_cache

FETCH_DAYS = 10
STALE_OK_S = 6 * 3600
RETRY_WAITS_S = (1.5, 4.0)

HOURLY_VARS = (
    "temperature_2m,relative_humidity_2m,wind_speed_10m,uv_index,"
    "apparent_temperature,shortwave_radiation,cloud_cover,"
    "precipitation_probability,weather_code,is_day"
)

# cell -> (time fetched, response): fallback when Open-Meteo fails
_last_good: Dict[str, Tuple[float, Dict[str, Any]]] = {}
_LAST_GOOD_MAX = 512


class OMWeatherError(Exception):
    pass


def _cell(lat: float, lon: float) -> str:
    # Round to ~1 km buckets to improve cache hit rate
    return f"{round(lat, 2)}:{round(lon, 2)}"


def _ck(lat: float, lon: float, days: int) -> str:
    return f"om_wx3:{_cell(lat, lon)}:d{days}"


def _url_and_params(lat: float, lon: float) -> Tuple[str, Dict[str, Any]]:
    params: Dict[str, Any] = {
        "latitude": lat,
        "longitude": lon,
        "hourly": HOURLY_VARS,
        "forecast_days": FETCH_DAYS,
        "timezone": "auto",
    }
    key = (os.getenv("OPEN_METEO_API_KEY") or "").strip()
    if key:
        params["apikey"] = key
        return "https://customer-api.open-meteo.com/v1/forecast", params
    return "https://api.open-meteo.com/v1/forecast", params


def _trim(js: Dict[str, Any], days: int) -> Dict[str, Any]:
    if days >= FETCH_DAYS:
        return js
    n = max(1, days) * 24
    out = dict(js)
    out["hourly"] = {k: (v[:n] if isinstance(v, list) else v)
                     for k, v in (js.get("hourly") or {}).items()}
    return out


def _fetch_full(lat: float, lon: float) -> Dict[str, Any]:
    if openmeteo_gate.blocked():
        raise OMWeatherError("Open-Meteo weather failed: skipped, rate limited recently (HTTP 429)")
    url, params = _url_and_params(lat, lon)
    last_exc: Exception | None = None
    for attempt in range(len(RETRY_WAITS_S) + 1):
        try:
            with httpx.Client(timeout=30.0) as c:
                r = c.get(url, params=params, headers={"Accept": "application/json"})
            if r.status_code == 429 or r.status_code >= 500:
                raise httpx.HTTPStatusError(
                    f"HTTP {r.status_code}", request=r.request, response=r)
            r.raise_for_status()
            return r.json()
        except Exception as e:  # network error, 429, 5xx, 4xx
            last_exc = e
            status = getattr(getattr(e, "response", None), "status_code", None)
            if status == 429:
                # Retrying a 429 only makes the user wait: back off for a while.
                openmeteo_gate.note_rate_limited("forecast HTTP 429")
                break
            retryable = status is None or status >= 500
            if not retryable or attempt >= len(RETRY_WAITS_S):
                break
            time.sleep(RETRY_WAITS_S[attempt])
    raise OMWeatherError(f"Open-Meteo weather failed: {last_exc}") from last_exc


def fetch_weather_hourly(
    lat: float,
    lon: float,
    days: int = 10,
) -> Dict[str, Any]:
    days = max(1, min(FETCH_DAYS, int(days)))
    full_key = _ck(lat, lon, FETCH_DAYS)

    cached = wx_cache.get(full_key)
    if cached:
        return _trim(cached, days)

    cell = _cell(lat, lon)
    try:
        js = _fetch_full(lat, lon)
    except OMWeatherError:
        stale = _last_good.get(cell)
        if stale and time.time() - stale[0] <= STALE_OK_S:
            out = dict(_trim(stale[1], days))
            out["stale_since"] = int(stale[0])
            return out
        raise

    wx_cache.set(full_key, js)
    if len(_last_good) >= _LAST_GOOD_MAX:
        _last_good.pop(min(_last_good, key=lambda k: _last_good[k][0]), None)
    _last_good[cell] = (time.time(), js)
    return _trim(js, days)
