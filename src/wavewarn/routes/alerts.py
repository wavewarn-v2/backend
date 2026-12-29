"""
Personalised heat alerts.

GET /alerts/personas  - the persona presets (for the app's picker)
GET /alerts/check     - alerts and today's advice for one place and persona

The app calls /alerts/check for each saved place from a background task and
notifies about alert ids it has not shown before.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from ..heatwave.alert_engine import evaluate
from ..heatwave.personas import PERSONAS, get_persona
from ..utils.aqi import STANDARD_NAQI, STANDARD_US_EPA
from ..utils.openmeteo_time import local_today_iso
from ..utils.weather_provider import get_weather_hourly
from . import heatwave_analysis, risk

router = APIRouter(prefix="/alerts", tags=["alerts"])


def fetch_inputs(latitude: float, longitude: float, cc: Optional[str]):
    """Heatwave analysis, 10-day forecast and the place's local date.

    Judge the whole 10-day window so a long spell gets its real colour
    (IMD colours depend on how many days it lasts). Same requests as the
    app's forecast screen, so they come from cache. Also used by /me.
    """
    fetch_days = 10
    # Fetch the shared hourly weather first so both calls below read it from
    # cache, then run the heatwave analysis (normals, official warnings) and
    # the forecast (air quality) side by side instead of one after another.
    try:
        today = local_today_iso(get_weather_hourly(latitude, longitude, days=fetch_days))
    except Exception:
        today = None
    with ThreadPoolExecutor(max_workers=2) as pool:
        hw_f = pool.submit(
            heatwave_analysis.heatwave_analysis_daily,
            latitude=latitude,
            longitude=longitude,
            country_code=cc,
            days=fetch_days,
            region_type=None,
        )
        fc_f = pool.submit(
            risk.model_10_day_forecast,
            lat=latitude,
            lon=longitude,
            days=fetch_days,
            aqi_standard=STANDARD_NAQI if cc == "IN" else STANDARD_US_EPA,
        )
        heatwave, forecast = hw_f.result(), fc_f.result()
    return heatwave, forecast, today


@router.get("/personas", response_model=dict)
def list_personas() -> Dict[str, Any]:
    return {"personas": [p.to_dict() for p in PERSONAS.values()]}


@router.get("/check", response_model=dict)
def check_alerts(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    persona: str = Query("general", description=f"One of: {', '.join(PERSONAS)}"),
    country_code: Optional[str] = Query(None, description="ISO-2 country code"),
    days: int = Query(3, ge=1, le=7, description="How many days ahead to alert on"),
    heat_limit_c: Optional[float] = Query(None, ge=25, le=50, description="Personal heat limit (feels-like) from /me/heat-profile"),
    cold_limit_c: Optional[float] = Query(None, ge=-5, le=20, description="Personal cold limit (feels-like) from /me/heat-profile"),
) -> Dict[str, Any]:
    p = (persona or "").strip().lower()
    if p not in PERSONAS:
        raise HTTPException(
            status_code=422,
            detail=f"persona must be one of {', '.join(PERSONAS)}",
        )
    cc = (country_code or "").strip().upper() or None
    heatwave, forecast, today = fetch_inputs(latitude, longitude, cc)

    result = evaluate(
        persona=get_persona(p),
        heatwave=heatwave,
        forecast=forecast,
        latitude=latitude,
        longitude=longitude,
        horizon_days=days,
        today=today,
        country_code=cc,
        heat_limit_c=heat_limit_c,
        cold_limit_c=cold_limit_c,
    )
    result["location"] = {"latitude": latitude, "longitude": longitude, "country_code": cc}
    result["official_status"] = (heatwave.get("official_warning") or {}).get("status")
    result["disclaimer"] = (
        "WaveWarn estimate in IMD style, not an official IMD warning. "
        "General guidance, not medical advice."
    )
    return result
