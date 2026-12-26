"""
GET /places/cool - nearest places to cool down, drink water or get help
(utils/cool_places.py, OpenStreetMap). Cached per ~1 km for a day.
GET /places/heatmap - satellite ground heat around a place (utils/heat_map.py,
NASA MODIS land surface temperature): hot spots and cool spots.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from ..heatwave.personas import emergency_number
from ..utils import cool_places, heat_map

router = APIRouter(prefix="/places", tags=["places"])


@router.get("/cool")
def cool(
    latitude: float = Query(..., ge=-90, le=90),
    longitude: float = Query(..., ge=-180, le=180),
    radius_m: int = Query(3000, ge=500, le=10000),
    kinds: Optional[str] = Query(None, description=f"comma list of {', '.join(cool_places.KIND_LABEL)}"),
    per_kind: int = Query(5, ge=1, le=20),
    country_code: Optional[str] = Query(None, max_length=2),
):
    want = [k.strip() for k in (kinds or "").split(",") if k.strip() in cool_places.KIND_LABEL] or None
    try:
        places = cool_places.fetch(latitude, longitude, radius_m)
    except Exception as e:
        raise HTTPException(status_code=503,
                            detail=f"Map data is not available right now ({type(e).__name__}).")
    return {
        "places": cool_places.pick(places, per_kind=per_kind, kinds=want),
        "kinds": [{"kind": k, "label": v} for k, v in cool_places.KIND_LABEL.items()],
        "emergency_number": emergency_number(country_code),
        "source": "OpenStreetMap contributors",
        "note": "Check it's open before you go. In an emergency call "
                f"{emergency_number(country_code)}.",
    }


@router.get("/heatmap")
def heatmap(
    latitude: float = Query(..., ge=-85, le=85),
    longitude: float = Query(..., ge=-180, le=180),
    radius_km: float = Query(8.0, ge=2.0, le=15.0),
):
    """Ground temperature in about 1 km cells around the place, from NASA
    satellites (8-day average, early afternoon), with the hottest and
    coolest spots and a plain-words line about where you are."""
    try:
        return heat_map.grid(latitude, longitude, radius_km)
    except Exception as e:
        raise HTTPException(status_code=503,
                            detail=f"Satellite heat map is not available right now ({type(e).__name__}).")
