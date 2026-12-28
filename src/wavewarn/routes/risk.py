# src/wavewarn/routes/risk.py

"""
WaveWarn Model-backed Risk Routes

Paths:
- /risk/model/live
- /risk/model/timeline
- /risk/model/forecast

All heat risk here comes from the single heat engine (heatwave_math, via
heatwave/heat_score.py). Weather comes from the provider layer, so the
OpenWeather fallback works here too.
"""

from ..utils.weather_codes import condition_from_wmo
from fastapi import APIRouter, Query, HTTPException
from typing import List, Dict, Any, Optional
from datetime import datetime, timezone
from ..models import RiskPoint, RiskTimeline

from ..heatwave.heat_score import hourly_heat_assessment
from ..heatwave.heatwave_math import TIER_ORDER
from ..utils.openmeteo_air_client import fetch_air_quality
from ..utils.forecast_utils import group_hourly_to_daily, daily_mean, daily_max, decay_extrapolate
from ..utils.weather_provider import get_weather_hourly
from ..utils.openmeteo_time import current_hour_index
from ..utils.aqi import STANDARD_US_EPA, STANDARDS, compute_aqi
from ..utils.data_status import FORECAST, EXTRAPOLATED
from ..utils.weather_codes import LABELS as CONDITION_LABELS, hour_condition
from ..heatwave.personas import PERSONAS, get_persona


router = APIRouter(prefix="/risk/model", tags=["risk-model"])


def _at(values, idx, default=None):
    """values[idx] if it exists and is not None, else default."""
    if values and 0 <= idx < len(values) and values[idx] is not None:
        return values[idx]
    return default


def fetch_weather(lat: float, lon: float, days: int) -> dict:
    """Hourly weather via the provider layer (caching lives in the provider clients)."""
    return get_weather_hourly(lat, lon, days=max(1, min(10, days)))


def drivers_from_assessment(a: Dict[str, Any]) -> Dict[str, float]:
    """
    REAL drivers: the measured heat indicators behind the tier.

    (The old code returned fixed fractions of the score - 60% / 30% / 10% -
    which were invented, not measured.)
    """
    out: Dict[str, float] = {}
    for key in ("heat_index_c", "wbgt_proxy_c", "apparent_temperature_c"):
        if a.get(key) is not None:
            out[key] = round(float(a[key]), 1)
    return out


POOR_AIR = {
    "unhealthy_for_sensitive", "unhealthy", "very_unhealthy", "hazardous",
    "poor", "very_poor", "severe",
}


# What a persona should do in an hour of each heat-stress band. The general
# persona keeps the default wording. Commuters only get theirs in commute
# hours; at night, older adults and people mostly indoors get a hot-night tip.
PERSONA_HOUR_ACTIONS: Dict[str, Dict[str, str]] = {
    "outdoor_worker": {
        "caution": "Rest in shade 10 min every hour, keep water close",
        "moderate": "Rest in shade every 45 min, a glass of water every 20 min",
        "high": "Move heavy work to cooler hours, rest every 30 min, drink ORS",
        "extreme": "Stop hard work outside, rest in shade and drink ORS",
    },
    "older_adult": {
        "caution": "Stay in shade and sip water often",
        "moderate": "Stay in a cool room, drink water every hour",
        "high": "Stay indoors in the coolest room, use fans and wet cloths",
        "extreme": "Do not go out; keep cool and have someone check on you",
    },
    "student": {
        "caution": "Carry water and a cap",
        "moderate": "Play in shade, drink water every break",
        "high": "No outdoor sports now, rest in shade",
        "extreme": "Stay indoors, no outdoor activity",
    },
    "commuter": {
        "caution": "Carry water for the journey",
        "moderate": "Cover your head, avoid waiting in the sun",
        "high": "Travel later if you can, carry water and cover your head",
        "extreme": "Avoid travel now, wait in shade or AC",
    },
    "indoor": {
        "caution": "Close curtains on sunny windows",
        "moderate": "Keep rooms cool with curtains and fans, drink water",
        "high": "Stay in the coolest room, drink water often",
        "extreme": "Stay in the coolest room, check on neighbours living alone",
    },
}
HOT_NIGHT_ACTION = "Hot night: sleep in the coolest room, use a fan and drink water"


def _persona_action(persona, tier: str, hour, daytime: bool):
    if persona is None or tier not in ("caution", "moderate", "high", "extreme"):
        return None
    pid = getattr(persona, "id", None)
    if not daytime and pid in ("older_adult", "indoor") and tier != "caution":
        return HOT_NIGHT_ACTION
    if pid == "commuter" and hour is not None and not persona.in_exposure(hour):
        return None
    return PERSONA_HOUR_ACTIONS.get(pid, {}).get(tier)


def hour_tip(
    tier: str,
    *,
    persona=None,
    temp=None,
    heat_index=None,
    wbgt=None,
    rh=None,
    wind=None,
    uv=None,
    rain_pct=None,
    is_day=None,
    hour=None,
    aqi_category=None,
) -> str:
    """
    One line for an hour card, built from that hour's numbers: what it feels
    like and what to do. At most one extra note (rain, UV, hot wind or air).
    With a persona (heatwave.personas.Persona) the "what to do" part is the
    persona's own action for that heat-stress band.
    """
    if tier == "unknown":
        return "Heat data unavailable for this hour."
    daytime = bool(is_day) if is_day is not None else (hour is not None and 7 <= hour <= 18)
    feels = heat_index if heat_index is not None else temp
    f = f"{round(feels)}°" if feels is not None else None

    if tier == "extreme":
        main = "Dangerous heat" + (f", feels like {f}" if f else "") + ". Stay indoors or in cool shade"
    elif tier == "high":
        if wbgt is not None and wbgt >= 31:
            main = f"WBGT {round(wbgt)}°: no hard outdoor work, rest often in shade"
        elif rh is not None and rh >= 65:
            main = "Hot and humid" + (f", feels like {f}" if f else "") + ". Take cooling breaks"
        else:
            main = "Very hot" + (f", feels like {f}" if f else "") + ". Avoid the sun now"
    elif tier == "moderate":
        main = ("Feels like " + f + ". " if f else "") + "Drink water and take shade breaks"
    elif tier == "caution":
        main = "Warm" + (f", feels like {f}" if f else "") + ". Carry water, use shade"
    else:
        main = "Comfortable. Good time to be outside" if daytime else "Comfortable and cooler"

    action = _persona_action(persona, tier, hour, daytime)
    if action:
        head = {"extreme": "Dangerous heat", "high": "Very hot",
                "moderate": "Hot", "caution": "Warm"}[tier]
        if tier == "high" and wbgt is not None and wbgt >= 31:
            head = f"WBGT {round(wbgt)}°"
            main = f"{head}. {action}"
        else:
            main = head + (f", feels like {f}" if f else "") + f". {action}"

    extra = None
    if rain_pct is not None and rain_pct >= 60:
        extra = f"rain likely ({round(rain_pct)}%)"
    elif daytime and uv is not None and uv >= 8:
        extra = f"UV {round(uv)} is very high, cover up"
    elif temp is not None and temp >= 40 and wind is not None and wind >= 20:
        extra = "hot dry wind, cover your head and drink water"
    elif aqi_category in POOR_AIR:
        extra = "air is poor, avoid hard exercise"
    return f"{main}; {extra}." if extra else f"{main}."


def hourly_aqi_by_time(
    lat: float, lon: float, days: int, standard: str = STANDARD_US_EPA
) -> Dict[str, Dict[str, Any]]:
    """
    AQI for each forecast hour (first 5 days), keyed by local time string.
    Indicative only: official AQI uses 24-hour (PM2.5) and 8-hour (O3)
    averages, so a single hour can read higher or lower than the daily index.
    """
    try:
        aq = fetch_air_quality(lat, lon, days=min(days, 5))
    except Exception:
        return {}
    hh = aq.get("hourly", {}) or {}
    times = hh.get("time", []) or []
    pm25 = hh.get("pm2_5", []) or []
    pm10 = hh.get("pm10", []) or []
    o3 = hh.get("ozone", []) or []
    no2 = hh.get("nitrogen_dioxide", []) or []

    def at(arr, i):
        return arr[i] if i < len(arr) else None

    out: Dict[str, Dict[str, Any]] = {}
    for i, t in enumerate(times):
        p, p10, o, n = at(pm25, i), at(pm10, i), at(o3, i), at(no2, i)
        if p is None and o is None and p10 is None and n is None:
            continue
        a = compute_aqi(p, None if o is None else float(o) / 2.0, standard,
                        pm10_ugm3=p10, no2_ugm3=n)
        if a.get("aqi") is None:
            continue
        out[t] = {"aqi": a["aqi"], "category": a["category"],
                  "standard": a["standard"], "dominant": a["dominant"]}
    return out


def daily_insight(heat_tier: str, aq_tier_value: str | None, peak_hour) -> str:
    heat_text = {
        "safe": "Safe heat",
        "caution": "Mild heat",
        "moderate": "Moderate heat",
        "high": "High heat",
        "extreme": "Extreme heat",
    }.get(heat_tier, "Heat risk")

    aq_text = {
        "satisfactory": "satisfactory AQI",
        "poor": "poor AQI",
        "very_poor": "very poor AQI",
        "severe": "severe AQI",
        "good": "good AQI",
        "moderate": "moderate AQI",
        "unhealthy_for_sensitive": "sensitive AQI",
        "unhealthy": "poor AQI",
        "very_unhealthy": "very poor AQI",
        "hazardous": "hazardous AQI",
    }.get(aq_tier_value, None)

    if peak_hour is None:
        if aq_text:
            return f"{heat_text}, {aq_text}"
        return heat_text

    if aq_text:
        return f"{heat_text}, {aq_text} • Peak around {peak_hour}:00"

    return f"{heat_text} • Peak around {peak_hour}:00"


def get_daily_air_quality(
    lat: float, lon: float, days: int, standard: str = STANDARD_US_EPA
) -> Dict[str, Dict[str, Any]]:
    try:
        aq_days = min(days, 5)
        extend_days = max(0, min(5, days - aq_days))

        aq = fetch_air_quality(lat, lon, days=aq_days)
        hh = aq.get("hourly", {})

        times = hh.get("time", [])
        pm25 = hh.get("pm2_5", []) or []
        ozone_ugm3 = hh.get("ozone", []) or []
        ozone_ppb = [None if v is None else float(v) / 2.0 for v in ozone_ugm3]
        pm10 = hh.get("pm10", []) or []
        no2 = hh.get("nitrogen_dioxide", []) or []

        pm25_by_day = group_hourly_to_daily(times, pm25)
        o3_by_day = group_hourly_to_daily(times, ozone_ppb)

        pm25_daily = daily_mean(pm25_by_day)
        o3_daily = daily_mean(o3_by_day)
        pm10_daily = daily_mean(group_hourly_to_daily(times, pm10)) if pm10 else {}
        no2_daily = daily_mean(group_hourly_to_daily(times, no2)) if no2 else {}

        days_sorted = sorted(pm25_daily.keys() | o3_daily.keys())
        out: Dict[str, Dict[str, Any]] = {}

        for d in days_sorted:
            p = pm25_daily.get(d)
            o = o3_daily.get(d)
            p10 = pm10_daily.get(d)
            n = no2_daily.get(d)

            a = compute_aqi(p, o, standard, pm10_ugm3=p10, no2_ugm3=n)

            out[d] = {
                "aqi": a["aqi"],
                "tier": a["tier"],
                "category": a["category"],
                "standard": a["standard"],
                "standard_name": a["standard_name"],
                "pm25_ugm3": p,
                "pm10_ugm3": p10,
                "no2_ugm3": n,
                "dominant": a["dominant"],
                "o3_ppb": o,
                "o3_ugm3": a["o3_ugm3"],
                "source": "Open-Meteo AQ",
                "confidence": "high",
                "data_status": FORECAST,
                "components": a["components"],
            }

        if extend_days == 0 or not days_sorted:
            return out

        wx = fetch_weather(lat, lon, days=min(10, days))
        wh = wx.get("hourly", {})

        wt = wh.get("time", [])
        t2m = wh.get("temperature_2m", []) or []
        wspd = wh.get("wind_speed_10m", []) or []

        t_by_day = group_hourly_to_daily(wt, t2m)
        w_by_day = group_hourly_to_daily(wt, wspd)

        t_daily_max = daily_max(t_by_day)
        w_daily_mean = daily_mean(w_by_day)

        last_aq_date = days_sorted[-1]
        ref_t = t_daily_max.get(last_aq_date) or 30.0
        ref_w = w_daily_mean.get(last_aq_date) or 2.0

        last_pm25 = pm25_daily.get(last_aq_date)
        last_o3 = o3_daily.get(last_aq_date)

        pm25_decay = decay_extrapolate(last_pm25, extend_days, half_life_days=3.0)
        o3_decay = decay_extrapolate(last_o3, extend_days, half_life_days=3.0)
        pm10_decay = decay_extrapolate(pm10_daily.get(last_aq_date), extend_days, half_life_days=3.0)
        no2_decay = decay_extrapolate(no2_daily.get(last_aq_date), extend_days, half_life_days=3.0)

        wx_days_sorted = sorted(t_daily_max.keys())

        for i in range(extend_days):
            try:
                idx = wx_days_sorted.index(last_aq_date) + (i + 1)
            except Exception:
                idx = len(days_sorted) + i

            if idx >= len(wx_days_sorted):
                continue

            d = wx_days_sorted[idx]
            tmax = t_daily_max.get(d, ref_t)
            wavg = w_daily_mean.get(d, ref_w)

            temp_adj = min(0.20, max(-0.20, 0.03 * ((tmax - ref_t) / 2.0)))
            wind_adj_pm = min(0.20, max(-0.20, -0.03 * ((wavg - ref_w) / 2.0)))
            wind_adj_o3 = min(0.20, max(-0.20, 0.01 * ((wavg - ref_w) / 2.0)))

            base_pm = pm25_decay[i] if pm25_decay else None
            base_o3 = o3_decay[i] if o3_decay else None

            pm_est = None if base_pm is None else max(0.0, base_pm * (1.0 + temp_adj + wind_adj_pm))
            o3_est = None if base_o3 is None else max(0.0, base_o3 * (1.0 + temp_adj + wind_adj_o3))

            # PM10 follows PM2.5's wind adjustment; NO2 is local traffic and
            # industry, so only the plain decay is used.
            base_p10 = pm10_decay[i] if pm10_decay else None
            p10_est = None if base_p10 is None else max(0.0, base_p10 * (1.0 + temp_adj + wind_adj_pm))
            n_est = no2_decay[i] if no2_decay else None

            a = compute_aqi(pm_est, o3_est, standard, pm10_ugm3=p10_est, no2_ugm3=n_est)

            out[d] = {
                "aqi": a["aqi"],
                "tier": a["tier"],
                "category": a["category"],
                "standard": a["standard"],
                "standard_name": a["standard_name"],
                "pm25_ugm3": pm_est,
                "pm10_ugm3": p10_est,
                "no2_ugm3": n_est,
                "dominant": a["dominant"],
                "o3_ppb": o3_est,
                "o3_ugm3": a["o3_ugm3"],
                "source": "Extrapolated (AQ decay + met adj)",
                "confidence": "low",
                "data_status": EXTRAPOLATED,
                "components": a["components"],
            }

        return out

    except Exception:
        return {}


@router.get("/live", response_model=dict)
def model_live_risk(
    lat: float = Query(..., description="Latitude"),
    lon: float = Query(..., description="Longitude"),
):
    try:
        js = fetch_weather(lat, lon, days=2)
        h = js.get("hourly", {})

        # Index 0 is MIDNIGHT local time, not now: use the current local hour.
        idx = current_hour_index(js)

        times = h.get("time", [])
        t_now = _at(h.get("temperature_2m", []), idx)
        rh_now = _at(h.get("relative_humidity_2m", []), idx)
        wind_now = _at(h.get("wind_speed_10m", []), idx)
        radiation_now = _at(h.get("shortwave_radiation", []), idx)
        cloud_now = _at(h.get("cloud_cover", []), idx)

        a = hourly_heat_assessment(t_now, rh_now, wind_now, radiation_now)
        code_now = _at(h.get("weather_code", []), idx)
        pop_now = _at(h.get("precipitation_probability", []), idx)
        # The next three hours: is rain, a storm or snow on the way? (for the
        # app's weather colours and the "rain soon" line)
        soon_codes = [c for c in (h.get("weather_code") or [])[idx:idx + 4] if c is not None]
        soon_pops = [p for p in (h.get("precipitation_probability") or [])[idx:idx + 4]
                     if isinstance(p, (int, float))]
        conds = [condition_from_wmo(c) for c in soon_codes]
        wet_soon = next((k for k in ("thunderstorm", "snow", "rain", "showers", "drizzle")
                         if k in conds), None)
        if wet_soon is None and soon_pops and max(soon_pops) >= 70:
            wet_soon = "rain"

        return {
            "ok": True,
            "when": datetime.now(timezone.utc).isoformat(),
            "weather_time_local": _at(times, idx),
            "data_status": FORECAST,          # model value for the current hour, not a station reading
            "provider": js.get("provider"),
            "fallback_reason": js.get("fallback_reason"),
            "location": {
                "lat": lat,
                "lon": lon,
            },
            "score": a["score"],
            "tier": a["tier"],
            "weather": {
                "temperature_c": t_now,
                "humidity_percent": rh_now,
                "wind_speed_kmh": wind_now,
                "solar_radiation": radiation_now,
                "cloud_cover_percent": cloud_now,
                "weather_code": code_now,
                "condition": condition_from_wmo(code_now),
                "precipitation_probability_percent": pop_now,
            },
            "next_3h": {
                "wet": wet_soon,
                "rain_max_percent": max(soon_pops) if soon_pops else None,
            },
            "drivers": drivers_from_assessment(a),
        }

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Weather fetch/compute failed: {e}",
        )


@router.get("/timeline", response_model=RiskTimeline)
def model_risk_timeline(
    lat: float = Query(..., description="Latitude"),
    lon: float = Query(..., description="Longitude"),
    hours: int = Query(24, ge=1, le=72, description="How many hours ahead"),
):
    try:
        # +1 day because hourly data starts at local midnight
        js = fetch_weather(lat, lon, days=(hours + 23) // 24 + 1)
        h = js.get("hourly", {})

        times = h.get("time", [])
        temps = h.get("temperature_2m", [])
        rhs = h.get("relative_humidity_2m", [])
        winds = h.get("wind_speed_10m", [])
        solar = h.get("shortwave_radiation", [])

        points: List[RiskPoint] = []

        start = current_hour_index(js)

        available = min(len(temps), len(rhs) if rhs else len(temps)) - start
        total_points = max(0, min(hours, available))

        for i in range(total_points):
            j = start + i

            ts = times[j] if j < len(times) else ""
            hour_local = int(ts[11:13]) if len(ts) >= 13 else (start + i) % 24

            a = hourly_heat_assessment(
                _at(temps, j), _at(rhs, j), _at(winds, j), _at(solar, j)
            )

            points.append(
                RiskPoint(
                    hour=hour_local,
                    score=int(a["score"]),
                    tier=a["tier"],
                    drivers=drivers_from_assessment(a),
                )
            )

        return RiskTimeline(
            ok=True,
            location={
                "lat": lat,
                "lon": lon,
            },
            points=points,
        )

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Weather fetch/compute failed: {e}",
        )


@router.get("/forecast", response_model=dict)
def model_10_day_forecast(
    lat: float = Query(..., description="Latitude"),
    lon: float = Query(..., description="Longitude"),
    days: int = Query(10, ge=1, le=10, description="Forecast days"),
    aqi_standard: str = Query(
        STANDARD_US_EPA,
        description="AQI scale: us_epa (default) or naqi (India CPCB).",
    ),
    persona: Optional[str] = Query(
        None,
        description="Persona id (see /alerts/personas) to tailor each hour's tip.",
    ),
):
    if aqi_standard not in STANDARDS:
        raise HTTPException(
            status_code=422,
            detail=f"aqi_standard must be one of {', '.join(STANDARDS)}",
        )
    if not isinstance(persona, str):  # called directly from Python (alerts route)
        persona = None
    if persona is not None and persona.strip().lower() not in PERSONAS:
        raise HTTPException(
            status_code=422,
            detail=f"persona must be one of {', '.join(PERSONAS)}",
        )
    p_obj = get_persona(persona) if persona else None
    try:
        hours = days * 24
        js = fetch_weather(lat, lon, days=days)
        daily_aq = get_daily_air_quality(lat, lon, days, aqi_standard)
        aqi_hourly = hourly_aqi_by_time(lat, lon, days, aqi_standard)

        h = js.get("hourly", {})

        times = h.get("time", [])
        temps = h.get("temperature_2m", [])
        rhs = h.get("relative_humidity_2m", [])
        winds = h.get("wind_speed_10m", [])
        radiation = h.get("shortwave_radiation", [])
        clouds = h.get("cloud_cover", [])
        uvs = h.get("uv_index", []) or []
        pops = h.get("precipitation_probability", []) or []
        codes = h.get("weather_code", []) or []
        is_days = h.get("is_day", []) or []

        days_map = {}

        total = min(
            hours,
            len(times),
            len(temps),
            len(rhs),
        )

        for i in range(total):
            time_value = times[i]

            date_part = time_value.split("T")[0]
            hour_part = int(time_value.split("T")[1].split(":")[0])

            temp = temps[i] if i < len(temps) else None
            rh = rhs[i] if i < len(rhs) else None
            wind = winds[i] if i < len(winds) else None
            rad = radiation[i] if i < len(radiation) else None
            cloud = clouds[i] if i < len(clouds) else None
            uv = _at(uvs, i)
            pop = _at(pops, i)
            code = _at(codes, i)
            is_day = _at(is_days, i)
            condition, condition_source = hour_condition(code, cloud)
            aqi_h = aqi_hourly.get(time_value)

            a = hourly_heat_assessment(temp, rh, wind, rad)

            hour_obj = {
                "hour": hour_part,
                "weather": {
                    "temperature_c": temp,
                    "humidity_percent": rh,
                    "wind_speed_kmh": wind,
                    "solar_radiation": rad,
                    "cloud_cover_percent": cloud,
                    "uv_index": None if uv is None else round(float(uv), 1),
                    "precipitation_probability_percent": pop,
                    "weather_code": code,
                    "condition": condition,
                    "condition_label": CONDITION_LABELS.get(condition) if condition else None,
                    "condition_source": condition_source,
                    "is_day": None if is_day is None else bool(is_day),
                },
                "air_quality": aqi_h,
                "risk": {
                    "score": a["score"],
                    "tier": a["tier"],
                    "drivers": drivers_from_assessment(a),
                    "insight": hour_tip(
                        a["tier"],
                        persona=p_obj,
                        temp=temp,
                        heat_index=a.get("heat_index_c"),
                        wbgt=a.get("wbgt_proxy_c"),
                        rh=rh,
                        wind=wind,
                        uv=uv,
                        rain_pct=pop,
                        is_day=is_day,
                        hour=hour_part,
                        aqi_category=(aqi_h or {}).get("category"),
                    ),
                },
            }

            if date_part not in days_map:
                days_map[date_part] = {
                    "date": date_part,
                    "hourly": [],
                }

            days_map[date_part]["hourly"].append(hour_obj)

        final_days = []

        for _, day_data in days_map.items():
            hourly = day_data["hourly"]

            scores = [x["risk"]["score"] for x in hourly]

            max_score = max(scores) if scores else 0
            min_score = min(scores) if scores else 0
            avg_score = round(sum(scores) / len(scores), 2) if scores else 0

            peak_hour = (
                max(hourly, key=lambda x: x["risk"]["score"])["hour"]
                if hourly
                else None
            )

            safest_hour = (
                min(hourly, key=lambda x: x["risk"]["score"])["hour"]
                if hourly
                else None
            )

            temps_day = [
                x["weather"]["temperature_c"]
                for x in hourly
                if x["weather"]["temperature_c"] is not None
            ]

            humidity_day = [
                x["weather"]["humidity_percent"]
                for x in hourly
                if x["weather"]["humidity_percent"] is not None
            ]

            # The day's tier is its WORST hour (a dangerous afternoon must not be
            # averaged away by a cool morning). The old code used the average.
            known_tiers = [x["risk"]["tier"] for x in hourly if x["risk"]["tier"] in TIER_ORDER]
            daily_tier = (
                max(known_tiers, key=lambda t: TIER_ORDER[t]) if known_tiers else "unknown"
            )

            aq_for_day = daily_aq.get(day_data["date"])
            aq_tier_value = (aq_for_day.get("category") or aq_for_day.get("tier")) if aq_for_day else None

            day_data["daily"] = {
                "max_score": max_score,
                "min_score": min_score,
                "avg_score": avg_score,
                "tier": daily_tier,
                "peak_hour": peak_hour,
                "safest_hour": safest_hour,
                "max_temperature_c": max(temps_day) if temps_day else None,
                "min_temperature_c": min(temps_day) if temps_day else None,
                "avg_humidity_percent": (
                    round(sum(humidity_day) / len(humidity_day), 2)
                    if humidity_day
                    else None
                ),
                "air_quality": aq_for_day,
                "insight": daily_insight(daily_tier, aq_tier_value, peak_hour),
                "data_status": FORECAST,
            }

            final_days.append(day_data)

        return {
            "ok": True,
            "location": {
                "lat": lat,
                "lon": lon,
            },
            "provider": js.get("provider"),
            "fallback_reason": js.get("fallback_reason"),
            "persona": p_obj.id if p_obj else None,
            "days_requested": days,
            "days_returned": len(final_days),
            "days": final_days,
        }

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"10-day forecast failed: {e}",
        )
