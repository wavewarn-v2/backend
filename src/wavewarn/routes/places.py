"""
GET /places/cool - nearest places to cool down, drink water or get help
(utils/cool_places.py, OpenStreetMap). Cached per ~1 km for a day.
"""

from __future__ import annotations

from typing import Optional

from fastapi import APIRouter, HTTPException, Query

from ..heatwave.personas import emergency_number
from ..utils import cool_places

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
