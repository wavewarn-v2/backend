# src/wavewarn/routes/risk_unified_daily.py
from fastapi import APIRouter, Query, HTTPException
from typing import Dict, Any, List, Optional

from ..utils.settings import CFG
from ..utils.weather_provider import get_hourly_weather, WeatherProviderError
from ..utils.openmeteo_air_client import fetch_air_quality, OMAirError
from ..utils.heat_math import heat_index_c, wbgt_shade_c, tier_from_heat
from ..utils.aqi import aqi_overall, aqi_tier
from ..utils.risk_unified import (
    combine_tiers, worse_tier, worse_aqi_tier, COMMON_ORDER,
)
from ..utils.data_status import (
    FORECAST, OBSERVED, EXTRAPOLATED, MISSING, weakest_status,
)
from ..routes.forecast_air_summary import air_forecast_summary
from ..utils.waqi_client import fetch_geo, extract_latest

router = APIRouter(prefix="/risk", tags=["risk"])


def _row(date: str, heat_t: str, aqi_t: str, score: int, tier: str,
         heat_status: str, aqi_status: str, confidence: str) -> Dict[str, Any]:
    components = {"heat": heat_status, "aqi": aqi_status}
    return {
        "date": date,
        "score": score,
        "tier": tier,
        "heat_tier": heat_t,
        "aqi_tier": aqi_t,
        "components": components,
        # the LEAST certain component that has data
        "data_status": weakest_status(*components.values()),
        "confidence": confidence,
    }


@router.get("/unified/daily")
def unified_daily(
    lat: float = Query(...),
    lon: float = Query(...),
    days_hourly: int = Query(5, ge=1, le=5, description="Days with hourly AQ (1–5)"),
    extend_days: int = Query(5, ge=0, le=5, description="Extra days using AQ extrapolation (0–5)"),
    w_heat: Optional[float] = Query(None, ge=0.0, le=1.0),
    w_aqi:  Optional[float] = Query(None, ge=0.0, le=1.0),
    use_waqi_day1: bool = Query(True, description="Use live WAQI as Day 1's AQI component when available"),
) -> Dict[str, Any]:
    """
    Daily exposure. Every row carries heat_tier, aqi_tier, the combined tier,
    a per-component status and an overall data_status (the least certain
    component that has data):

      heat forecast + aqi forecast      -> forecast
      Day 1 with live WAQI              -> heat forecast, aqi observed  (overall: forecast)
      beyond the AQ horizon             -> aqi extrapolated             (overall: extrapolated, low confidence)
      no usable AQI for the day         -> aqi missing, heat only       (overall: forecast, medium confidence)
    """
    try:
        weight_heat = w_heat if w_heat is not None else CFG.weight_heat
        weight_aqi  = w_aqi  if w_aqi  is not None else CFG.weight_aqi

        total_days = min(10, days_hourly + extend_days)

        wx = get_hourly_weather(lat, lon, days=total_days)
        aq = fetch_air_quality(lat, lon, days=days_hourly)

        wt = wx.get("hourly", {}) or {}
        at = aq.get("hourly", {}) or {}

        times: List[str] = wt.get("time", []) or []
        t2m  = wt.get("temperature_2m", []) or []
        rh2m = wt.get("relative_humidity_2m", []) or []
        if not times:
            return {"ok": False, "msg": "No hourly weather data to aggregate."}

        aq_times = at.get("time", []) or []
        pm25 = at.get("pm2_5", []) or []
        o3ug = at.get("ozone", []) or []
        aq_by_ts = {}
        for i, ts in enumerate(aq_times):
            p = pm25[i] if i < len(pm25) else None
            o = o3ug[i] if i < len(o3ug) else None
            aq_by_ts[ts] = (p, None if o is None else float(o) / 2.0)

        # ---- per-day accumulation (weather and AQ matched by timestamp) ----
        days: Dict[str, Dict[str, Any]] = {}
        for i, ts in enumerate(times):
            t  = t2m[i]  if i < len(t2m)  else None
            rh = rh2m[i] if i < len(rh2m) else None
            heat_t = tier_from_heat(heat_index_c(t, rh), wbgt_shade_c(t, rh))

            d = days.setdefault(ts[:10], {"heat": "unknown", "aqi": "unknown", "combined": None})
            d["heat"] = worse_tier(d["heat"], heat_t)

            if ts in aq_by_ts:
                p, o = aq_by_ts[ts]
                aqi_t = aqi_tier(aqi_overall(p, o))
                score, tier = combine_tiers(heat_t, aqi_t, w_heat=weight_heat, w_aqi=weight_aqi)
                d["aqi"] = worse_aqi_tier(d["aqi"], aqi_t)
                key = (COMMON_ORDER[tier], score)
                if d["combined"] is None or key > (COMMON_ORDER[d["combined"][1]], d["combined"][0]):
                    d["combined"] = (score, tier)

        dates = sorted(days)
        rows: Dict[str, Dict[str, Any]] = {}

        for date in dates:
            d = days[date]
            if d["combined"] is not None:
                score, tier = d["combined"]
                rows[date] = _row(date, d["heat"], d["aqi"], score, tier,
                                  FORECAST, FORECAST, "high")

        # ---- Day 1: live WAQI replaces the AQI component (heat is kept) ----
        if use_waqi_day1 and dates and dates[0] in rows:
            try:
                latest = extract_latest(fetch_geo(lat, lon))
                waqi_aqi = aqi_tier(aqi_overall(latest.get("pm25"), latest.get("o3")))
                if waqi_aqi != "unknown":
                    heat_t = days[dates[0]]["heat"]
                    score, tier = combine_tiers(heat_t, waqi_aqi, w_heat=weight_heat, w_aqi=weight_aqi)
                    rows[dates[0]] = _row(dates[0], heat_t, waqi_aqi, score, tier,
                                          FORECAST, OBSERVED, "high (live WAQI)")
            except Exception:
                pass  # live enrichment is optional; never fail the endpoint for it

        # ---- Extension days: extrapolated AQ combined with the REAL weather-based heat tier ----
        if extend_days > 0:
            try:
                ext = air_forecast_summary(lat, lon, aq_days=days_hourly, extend_days=extend_days)
            except Exception:
                ext = None
            if isinstance(ext, dict) and ext.get("ok"):
                for r in ext.get("days", []):
                    if r.get("confidence") != "low":
                        continue
                    date = r["date"]
                    aqi_t = r["aqi"]["tier"]
                    heat_t = days.get(date, {}).get("heat", "unknown")
                    score, tier = combine_tiers(heat_t, aqi_t, w_heat=weight_heat, w_aqi=weight_aqi)
                    rows[date] = _row(date, heat_t, aqi_t, score, tier,
                                      FORECAST if heat_t != "unknown" else MISSING,
                                      EXTRAPOLATED, "low")

        # ---- Never lose heat information for days that still have no row ----
        for date in dates:
            if date not in rows:
                heat_t = days[date]["heat"]
                score, tier = combine_tiers(heat_t, "unknown", w_heat=weight_heat, w_aqi=weight_aqi)
                rows[date] = _row(date, heat_t, "unknown", score, tier,
                                  FORECAST, MISSING, "medium")

        return {
            "ok": True,
            "location": {"lat": lat, "lon": lon},
            "weights": {"heat": weight_heat, "aqi": weight_aqi},
            "provider_weather": wx.get("provider"),
            "fallback_reason": wx.get("fallback_reason"),
            "days": [rows[k] for k in sorted(rows)],
        }

    except (WeatherProviderError, OMAirError) as e:
        raise HTTPException(status_code=400, detail=str(e))
    except Exception as e:
        raise HTTPException(status_code=502, detail=f"Unified daily build failed: {e}")
