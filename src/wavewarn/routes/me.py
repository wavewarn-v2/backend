"""
Everything for one person at one place, in one call (the app's "For me" tab).

GET /me/briefing   - today's mode (heat / cold / mild), headline, steps that
                     follow the real weather, this person's hours, the next
                     10 days and any alerts
GET /me/safe-hours - when it is safe for this person to work, travel,
                     exercise or be out, today and the next days
GET /me/ride       - rider mode: the hours a delivery rider actually rides
                     (lunch, dinner), judged for heat, lightning, rain,
                     flooding, wind and air, with breaks and kit
GET /me/ai-status  - which AI providers are set up for the headline
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from ..heatwave import briefing
from ..heatwave.alert_engine import evaluate
from ..heatwave import climatology
from ..heatwave import ride as ride_mode
from ..heatwave import safe_hours as safe
from ..heatwave.heat_profile import compute_limit, home_climate, parse_health
from ..heatwave.personas import PERSONAS, get_persona
from ..utils import ai_text
from .alerts import fetch_inputs

router = APIRouter(prefix="/me", tags=["me"])


def ai_facts(b: Dict[str, Any], latitude: float, longitude: float) -> Dict[str, Any]:
    """The few facts the AI may use. Small on purpose, and the same facts
    give the same cache key, so a place costs one AI call per hour at most."""
    today = b.get("today") or {}
    yours = [h for h in b.get("hours") or [] if h.get("yours") and h.get("feels_like_c") is not None]
    peak = max(yours, key=lambda h: h["feels_like_c"], default=None) if b["mode"] == "heat" else \
        min(yours, key=lambda h: h["feels_like_c"], default=None) if b["mode"] == "cold" else None
    air = today.get("air") or {}
    out: Dict[str, Any] = {
        "place": [round(latitude, 2), round(longitude, 2)],
        "date": b.get("date"),
        "person": b["persona"]["label"],
        "their_hours": b["persona"]["exposure_label"],
        "day_type": b["mode"],
        "warning_colour": b["level"],
        "high_c": _r(today.get("max_c")),
        "low_c": _r(today.get("min_c")),
        "worst_hour_in_their_hours": (
            {"time": peak["label"], "feels_like_c": _r(peak["feels_like_c"])} if peak else None),
        "best_hours_outside": [h["label"] for h in b.get("best_hours") or []],
        "air": air.get("label"),
        "uv_max": _r(today.get("uv_max")),
        "rain_chance_max_percent": _r(today.get("rain_max_percent")),
        "rule_based_line": b["headline"],
    }
    if b["mode"] == "cold":
        # Cold day: the heat limit and heat plan would only mislead.
        cl = b.get("cold_limit") or {}
        out["their_cold_limit_feels_like_c"] = cl.get("limit_c") if cl.get("asked") else None
        out["cold_advice"] = [s for s in b.get("steps") or []][:2]
    else:
        out["their_heat_limit_feels_like_c"] = (b.get("heat_limit") or {}).get("limit_c")
        out["their_day_plan"] = (b.get("you") or {}).get("text")
    return out


def _r(x: Optional[float]) -> Optional[int]:
    return round(x) if isinstance(x, (int, float)) else None


@router.get("/briefing", response_model=dict)
def me_briefing(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    persona: str = Query("general", description=f"One of: {', '.join(PERSONAS)}"),
    country_code: Optional[str] = Query(None, description="ISO-2 country code"),
    ai: bool = Query(True, description="Let AI word the headline (rules are the backup)"),
    age: Optional[str] = Query(None, description="child | adult | middle | older"),
    health: Optional[str] = Query(None, description="comma list: heart,bp,diabetes,kidney,lung,pregnant,medicines"),
    routine: Optional[str] = Query(None, description="outdoor | commute | indoor | student"),
    cooling: Optional[str] = Query(None, description="ac | cooler | fan | none"),
    tolerance: Optional[str] = Query(None, description="low | average | high"),
    home_summer_high_c: Optional[float] = Query(None, ge=-30, le=60),
    home_month_high_c: Optional[float] = Query(None, ge=-40, le=60),
    days_here: Optional[int] = Query(None, ge=0, le=100000, description="days since arriving; leave out if you live here"),
    used_to: Optional[str] = Query(None, description="very_hot | hot | warm | mild | cool"),
    recent: Optional[str] = Query(None, description="used | some | new"),
    cold_used_to: Optional[str] = Query(None, description="very_cold | cold | cool | warm"),
    warmth: Optional[str] = Query(None, description="heater | blankets | none"),
    cold_tolerance: Optional[str] = Query(None, description="low | average | high"),
) -> Dict[str, Any]:
    p = (persona or "").strip().lower()
    if p not in PERSONAS:
        raise HTTPException(status_code=422, detail=f"persona must be one of {', '.join(PERSONAS)}")
    cc = (country_code or "").strip().upper() or None
    per = get_persona(p)
    heatwave, forecast, today = fetch_inputs(latitude, longitude, cc)
    checked = evaluate(
        persona=per, heatwave=heatwave, forecast=forecast, latitude=latitude,
        longitude=longitude, horizon_days=3, today=today, country_code=cc,
    )
    profile = dict(age=age, health=parse_health(health), routine=routine, cooling=cooling,
                   tolerance=tolerance, home_summer_high_c=home_summer_high_c,
                   home_month_high_c=home_month_high_c, used_to=used_to, recent=recent,
                   cold_used_to=cold_used_to, warmth=warmth, cold_tolerance=cold_tolerance)

    def limit_for_day(i: int, high: Optional[float]):
        return compute_limit(**profile, place_high_c=high,
                             days_here=None if days_here is None else days_here + i)

    hw_today = next((d for d in heatwave.get("daily") or [] if d.get("date") == today), None) \
        or ((heatwave.get("daily") or [{}])[0])
    limit = limit_for_day(0, hw_today.get("max_temperature_c"))
    b = briefing.build(
        persona=per, heatwave=heatwave, forecast=forecast, today=today,
        country_code=cc, alerts=checked.get("alerts") or [],
        limit=limit, limit_for_day=limit_for_day,
    )
    if ai:
        line, source = ai_text.one_liner_quick(ai_facts(b, latitude, longitude), b["headline"])
        b["rules_headline"] = b["headline"]
        b["headline"], b["headline_source"] = line, source
    b["location"] = {"latitude": latitude, "longitude": longitude, "country_code": cc}
    b["official_status"] = (heatwave.get("official_warning") or {}).get("status")
    b["disclaimer"] = "WaveWarn estimate, not an official warning. General guidance, not medical advice."
    return b


@router.get("/ai-status", response_model=dict)
def me_ai_status() -> Dict[str, Any]:
    return ai_text.status()


@router.get("/heat-profile", response_model=dict)
def me_heat_profile(
    home_latitude: Optional[float] = Query(None, ge=-90, le=90),
    home_longitude: Optional[float] = Query(None, ge=-180, le=180),
    age: Optional[str] = None,
    health: Optional[str] = None,
    routine: Optional[str] = None,
    cooling: Optional[str] = None,
    tolerance: Optional[str] = None,
    used_to: Optional[str] = Query(None, description="very_hot | hot | warm | mild | cool"),
    recent: Optional[str] = Query(None, description="used | some | new"),
    cold_used_to: Optional[str] = Query(None, description="very_cold | cold | cool | warm"),
    warmth: Optional[str] = Query(None, description="heater | blankets | none"),
    cold_tolerance: Optional[str] = Query(None, description="low | average | high"),
    quick: bool = Query(False, description="skip the home-town climate lookup"),
) -> Dict[str, Any]:
    """Home town climate (what heat the person is used to) and the personal
    heat limit those answers give, with the reasons. Called once when the
    person sets up or edits their profile; the app keeps the home numbers
    and sends them with /me/briefing."""
    home = None
    if home_latitude is not None and home_longitude is not None and not quick:
        try:
            home = home_climate(climatology.get_normals(home_latitude, home_longitude))
        except Exception:
            home = None
    lim = compute_limit(age=age, health=parse_health(health), routine=routine,
                        cooling=cooling, tolerance=tolerance, used_to=used_to, recent=recent,
                        home_summer_high_c=(home or {}).get("summer_high_c"),
                        cold_used_to=cold_used_to, warmth=warmth, cold_tolerance=cold_tolerance)
    return {"home": home, "heat_limit": lim.to_dict(),
            "cold_limit": lim.cold.to_dict() if lim.cold else None}


@router.get("/safe-hours", response_model=dict)
def me_safe_hours(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    activity: str = Query("general", description=f"One of: {', '.join(safe.ACTIVITIES)}"),
    travel_mode: Optional[str] = Query(None, description=f"For travel: {', '.join(safe.TRAVEL_MODES)}"),
    duration_h: float = Query(1.0, ge=0.5, le=12, description="how long the task takes, in hours"),
    days: int = Query(3, ge=1, le=7),
    country_code: Optional[str] = Query(None, description="ISO-2 country code"),
    age: Optional[str] = Query(None, description="child | adult | middle | older"),
    health: Optional[str] = Query(None, description="comma list: heart,bp,diabetes,kidney,lung,pregnant,medicines"),
    routine: Optional[str] = Query(None, description="outdoor | commute | indoor | student"),
    cooling: Optional[str] = Query(None, description="ac | cooler | fan | none"),
    tolerance: Optional[str] = Query(None, description="low | average | high"),
    home_summer_high_c: Optional[float] = Query(None, ge=-30, le=60),
    home_month_high_c: Optional[float] = Query(None, ge=-40, le=60),
    days_here: Optional[int] = Query(None, ge=0, le=100000),
    used_to: Optional[str] = Query(None, description="very_hot | hot | warm | mild | cool"),
    recent: Optional[str] = Query(None, description="used | some | new"),
    cold_used_to: Optional[str] = Query(None, description="very_cold | cold | cool | warm"),
    warmth: Optional[str] = Query(None, description="heater | blankets | none"),
    cold_tolerance: Optional[str] = Query(None, description="low | average | high"),
) -> Dict[str, Any]:
    """Which hours are safe to work or travel: each waking hour judged
    against this person's own heat limit (plus work-rest steps for outdoor
    work, air, sun and storms), grouped into plain windows, with the best
    time for a task of the given length and tips."""
    act = (activity or "general").strip().lower()
    if act not in safe.ACTIVITIES:
        raise HTTPException(status_code=422, detail=f"activity must be one of {', '.join(safe.ACTIVITIES)}")
    cc = (country_code or "").strip().upper() or None
    _, forecast, today = fetch_inputs(latitude, longitude, cc)
    profile = dict(age=age, health=parse_health(health), routine=routine, cooling=cooling,
                   tolerance=tolerance, home_summer_high_c=home_summer_high_c,
                   home_month_high_c=home_month_high_c, used_to=used_to, recent=recent,
                   cold_used_to=cold_used_to, warmth=warmth, cold_tolerance=cold_tolerance)

    def limit_for_day(i: int, high: Optional[float]):
        return compute_limit(**profile, place_high_c=high,
                             days_here=None if days_here is None else days_here + i)

    out = safe.build(forecast=forecast, today=today, limit_for_day=limit_for_day,
                     activity=act, travel_mode=(travel_mode or "").strip().lower() or None,
                     duration_h=duration_h, days=days,
                     cold_sensitive=age in ("child", "older"))
    out["location"] = {"latitude": latitude, "longitude": longitude, "country_code": cc}
    out["disclaimer"] = ("WaveWarn estimate from the forecast and your heat profile. "
                         "General guidance, not medical advice.")
    return out


@router.get("/ride", response_model=dict)
def me_ride(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    shifts: Optional[str] = Query(None, description="riding hours, e.g. 11-15,18-23"),
    days: int = Query(2, ge=1, le=3),
    country_code: Optional[str] = Query(None, description="ISO-2 country code"),
    age: Optional[str] = Query(None),
    health: Optional[str] = Query(None),
    cooling: Optional[str] = Query(None),
    tolerance: Optional[str] = Query(None),
    home_summer_high_c: Optional[float] = Query(None, ge=-30, le=60),
    home_month_high_c: Optional[float] = Query(None, ge=-40, le=60),
    days_here: Optional[int] = Query(None, ge=0, le=100000),
    used_to: Optional[str] = Query(None),
    recent: Optional[str] = Query(None),
    cold_used_to: Optional[str] = Query(None),
    warmth: Optional[str] = Query(None),
    cold_tolerance: Optional[str] = Query(None),
) -> Dict[str, Any]:
    """Rider mode: each riding hour judged for heat (against the rider's own
    limit), lightning, rain, flooding, wind, fog and air, grouped by shift."""
    cc = (country_code or "").strip().upper() or None
    _, forecast, today = fetch_inputs(latitude, longitude, cc)
    profile = dict(age=age, health=parse_health(health), routine="outdoor", cooling=cooling,
                   tolerance=tolerance, home_summer_high_c=home_summer_high_c,
                   home_month_high_c=home_month_high_c, used_to=used_to, recent=recent,
                   cold_used_to=cold_used_to, warmth=warmth, cold_tolerance=cold_tolerance)

    def limit_for_day(i: int, high: Optional[float]):
        return compute_limit(**profile, place_high_c=high,
                             days_here=None if days_here is None else days_here + i)

    out = ride_mode.build(forecast=forecast, today=today, limit_for_day=limit_for_day,
                          shifts=shifts, days=days)
    out["location"] = {"latitude": latitude, "longitude": longitude, "country_code": cc}
    out["disclaimer"] = ("WaveWarn estimate from the forecast and your heat profile. "
                         "General guidance, not medical advice.")
    return out
