"""
Everything for one person at one place, in one call (the app's "For me" tab).

GET /me/briefing   - today's mode (heat / cold / mild), headline, steps that
                     follow the real weather, this person's hours, the next
                     10 days and any alerts
GET /me/ai-status  - which AI providers are set up for the headline
"""

from __future__ import annotations

from typing import Any, Dict, Optional

from fastapi import APIRouter, HTTPException, Query

from ..heatwave import briefing
from ..heatwave.alert_engine import evaluate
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
    return {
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


def _r(x: Optional[float]) -> Optional[int]:
    return round(x) if isinstance(x, (int, float)) else None


@router.get("/briefing", response_model=dict)
def me_briefing(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    persona: str = Query("general", description=f"One of: {', '.join(PERSONAS)}"),
    country_code: Optional[str] = Query(None, description="ISO-2 country code"),
    ai: bool = Query(True, description="Let AI word the headline (rules are the backup)"),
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
    b = briefing.build(
        persona=per, heatwave=heatwave, forecast=forecast, today=today,
        country_code=cc, alerts=checked.get("alerts") or [],
    )
    if ai:
        line, source = ai_text.one_liner(ai_facts(b, latitude, longitude), b["headline"])
        b["rules_headline"] = b["headline"]
        b["headline"], b["headline_source"] = line, source
    b["location"] = {"latitude": latitude, "longitude": longitude, "country_code": cc}
    b["official_status"] = (heatwave.get("official_warning") or {}).get("status")
    b["disclaimer"] = "WaveWarn estimate, not an official warning. General guidance, not medical advice."
    return b


@router.get("/ai-status", response_model=dict)
def me_ai_status() -> Dict[str, Any]:
    return ai_text.status()
