# src/wavewarn/utils/metno_weather_client.py
"""
Hourly forecast from MET Norway (api.met.no Locationforecast 2.0, free, no key).

Used when Open-Meteo refuses the server (HTTP 429 on shared hosts such as
Render). MET Norway gives about 9-10 days: hourly steps for the first ~2-3
days, then 6-hourly steps. The 6-hourly part is filled in hour by hour
(straight line between the two steps, condition and rain chance held), so the
result has the same Open-Meteo-style shape as the other providers.

MET Norway's terms ask for a User-Agent that names the app and a contact,
and for no more than one fetch per place per hour, which the 1 h cache does.
Set WAVEWARN_CONTACT_EMAIL (already used for the privacy page) so the
User-Agent carries it.

MET Norway gives times in UTC and no time zone. The local offset is
estimated: 5.5 h inside India and Sri Lanka, 5.75 h in Nepal, 6 h in
Bangladesh, otherwise the nearest hour from longitude.
"""
from __future__ import annotations

import os
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

import httpx

from .cache import wx_cache
from ..heatwave.heatwave_math import apparent_temperature_c

URL = "https://api.met.no/weatherapi/locationforecast/2.0/complete"
FETCH_DAYS = 10


class METNoError(Exception):
    pass


def _user_agent() -> str:
    contact = (os.getenv("WAVEWARN_CONTACT_EMAIL") or "").strip()
    base = "WaveWarn/1.0 (heat alert app; github.com/wavewarn-v2)"
    return f"{base} {contact}".strip()


def utc_offset_seconds(lat: float, lon: float) -> int:
    if 26.3 <= lat <= 30.5 and 80.0 <= lon <= 88.2:
        return int(5.75 * 3600)          # Nepal
    if 20.5 <= lat <= 26.7 and 88.0 <= lon <= 92.7:
        return 6 * 3600                  # Bangladesh
    if 5.5 <= lat <= 37.5 and 68.0 <= lon <= 97.5:
        return int(5.5 * 3600)           # India, Sri Lanka
    return int(round(lon / 15.0)) * 3600


# MET symbol (without _day/_night) -> WMO code
def wmo_from_symbol(symbol: Optional[str]) -> Optional[int]:
    if not symbol:
        return None
    s = symbol.split("_")[0]
    if "thunder" in s:
        return 95
    if "snow" in s or "sleet" in s:
        return 73 if "heavy" in s else 71
    if "showers" in s:
        return 82 if "heavy" in s else 80 if "light" in s else 81
    if "rain" in s:
        return 65 if "heavy" in s else 61 if "light" in s else 63
    if s == "fog":
        return 45
    return {"clearsky": 0, "fair": 1, "partlycloudy": 2, "cloudy": 3}.get(s)


def _lerp(a: Optional[float], b: Optional[float], f: float) -> Optional[float]:
    if a is None:
        return b
    if b is None:
        return a
    return round(a + (b - a) * f, 2)


def _step(entry: Dict[str, Any]) -> Dict[str, Any]:
    data = entry.get("data") or {}
    inst = (data.get("instant") or {}).get("details") or {}
    nxt = data.get("next_1_hours") or data.get("next_6_hours") or {}
    det = nxt.get("details") or {}
    wind = inst.get("wind_speed")
    return {
        "t": datetime.fromisoformat(entry["time"].replace("Z", "+00:00")),
        "temp": inst.get("air_temperature"),
        "rh": inst.get("relative_humidity"),
        "wind": None if wind is None else round(float(wind) * 3.6, 2),
        "cloud": inst.get("cloud_area_fraction"),
        "uv": inst.get("ultraviolet_index_clear_sky"),
        "pop": det.get("probability_of_precipitation"),
        "code": wmo_from_symbol((nxt.get("summary") or {}).get("symbol_code")),
    }


def normalize(js: Dict[str, Any], lat: float, lon: float, days: int) -> Dict[str, Any]:
    series = ((js.get("properties") or {}).get("timeseries")) or []
    steps = [_step(e) for e in series if e.get("time")]
    if not steps:
        raise METNoError("MET Norway returned no forecast steps")
    offset = utc_offset_seconds(lat, lon)

    # Fill every hour from the first step to the last one.
    hours: List[Dict[str, Any]] = []
    for a, b in zip(steps, steps[1:] + [None]):
        hours.append(a)
        if b is None:
            break
        gap = int((b["t"] - a["t"]).total_seconds() // 3600)
        for k in range(1, gap):
            f = k / gap
            hours.append({
                "t": a["t"] + timedelta(hours=k),
                **{x: _lerp(a[x], b[x], f) for x in ("temp", "rh", "wind", "cloud", "uv")},
                "pop": a["pop"], "code": a["code"],
            })

    # Half-hour zones (India 5:30) put MET's UTC hours at :30 local; each value
    # goes to the local hour it falls in.
    by_local: Dict[datetime, Dict[str, Any]] = {}
    for h in hours:
        lt = (h["t"] + timedelta(seconds=offset)).replace(tzinfo=None, minute=0)
        by_local.setdefault(lt, h)
    # Like OpenWeather, the list starts at the first forecast hour (now),
    # not at local midnight, and runs to the end of the last day asked for.
    start = min(by_local)
    last = max(by_local)
    end = start.replace(hour=0) + timedelta(days=days)
    n = min(int((end - start).total_seconds() // 3600),
            int((last - start).total_seconds() // 3600) + 1)

    cols: Dict[str, List[Any]] = {k: [] for k in (
        "time", "temperature_2m", "relative_humidity_2m", "wind_speed_10m",
        "apparent_temperature", "uv_index", "shortwave_radiation", "cloud_cover",
        "precipitation_probability", "weather_code", "is_day")}
    for i in range(max(0, n)):
        t = start + timedelta(hours=i)
        h = by_local.get(t) or {}
        temp, rh, wind = h.get("temp"), h.get("rh"), h.get("wind")
        cols["time"].append(t.strftime("%Y-%m-%dT%H:%M"))
        cols["temperature_2m"].append(temp)
        cols["relative_humidity_2m"].append(rh)
        cols["wind_speed_10m"].append(wind)
        cols["apparent_temperature"].append(
            None if temp is None or rh is None
            else round(apparent_temperature_c(temp, rh, wind), 2))
        cols["uv_index"].append(h.get("uv"))
        cols["shortwave_radiation"].append(None)
        cols["cloud_cover"].append(h.get("cloud"))
        cols["precipitation_probability"].append(h.get("pop"))
        cols["weather_code"].append(h.get("code"))
        cols["is_day"].append(None)
    return {"utc_offset_seconds": offset, "hourly": cols}


def fetch_weather_hourly(lat: float, lon: float, days: int = 10) -> Dict[str, Any]:
    days = max(1, min(FETCH_DAYS, int(days)))
    lat, lon = round(lat, 4), round(lon, 4)   # MET asks for at most 4 decimals
    key = f"metno_wx1:{round(lat, 2)}:{round(lon, 2)}"
    js = wx_cache.get(key)
    if not js:
        try:
            with httpx.Client(timeout=20.0) as c:
                r = c.get(URL, params={"lat": lat, "lon": lon},
                          headers={"User-Agent": _user_agent(), "Accept": "application/json"})
            r.raise_for_status()
            js = r.json()
        except Exception as e:
            raise METNoError(f"MET Norway weather failed: {e}") from e
        wx_cache.set(key, js)
    return normalize(js, lat, lon, days)
