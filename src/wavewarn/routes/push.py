"""
Push registration for the app (Firebase Cloud Messaging).

POST /push/register    - the app sends its FCM token, persona, UTC offset and places
POST /push/unregister  - stop push for a token
GET  /push/status      - (admin) whether FCM is set up, device count, last run
POST /push/run         - (admin) run the alert check now
"""

from __future__ import annotations

from typing import List, Optional

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field

from ..heatwave import push_runner
from ..heatwave.personas import PERSONAS
from ..utils import fcm, push_store
from ..utils.admin_auth import require_admin

router = APIRouter(prefix="/push", tags=["push"])


class Place(BaseModel):
    name: Optional[str] = Field(None, max_length=60)
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    country_code: Optional[str] = Field(None, max_length=2)
    role: Optional[str] = Field(None, max_length=10, description="here | home | work | saved")


class Registration(BaseModel):
    token: str = Field(..., min_length=20, max_length=4096)
    platform: str = Field("android", pattern="^(android|ios|web|macos)$")
    persona: str = "general"
    utc_offset_min: int = Field(330, ge=-720, le=840)
    places: List[Place] = Field(default_factory=list, max_length=push_store.MAX_PLACES)
    heat_limit_c: Optional[float] = Field(None, ge=25, le=50, description="personal heat limit")
    cold_limit_c: Optional[float] = Field(None, ge=-5, le=20, description="personal cold limit")


class Unregister(BaseModel):
    token: str = Field(..., min_length=20, max_length=4096)


@router.post("/register")
def register(reg: Registration):
    if not fcm.configured():
        raise HTTPException(status_code=503, detail="Push is not set up on this server.")
    persona = reg.persona.strip().lower()
    if persona not in PERSONAS:
        raise HTTPException(status_code=422, detail=f"persona must be one of {', '.join(PERSONAS)}")
    push_store.upsert_device(reg.token, reg.platform, persona, reg.utc_offset_min,
                             [dict(p.model_dump(), heat_limit_c=reg.heat_limit_c,
                                   cold_limit_c=reg.cold_limit_c) for p in reg.places])
    return {"ok": True, "places": len(reg.places), "check_every_minutes": push_runner.interval_minutes()}


@router.post("/unregister")
def unregister(body: Unregister):
    push_store.delete_device(body.token)
    return {"ok": True}


@router.get("/status", dependencies=[Depends(require_admin)])
def status():
    try:
        c = push_store.counts()
    except Exception as e:
        c = {"error": type(e).__name__}
    return {"fcm_configured": fcm.configured(),
            "storage": "postgres" if push_store.db_url() else "sqlite",
            "check_every_minutes": push_runner.interval_minutes(),
            "counts": c, "last_run": push_runner.last_run or None}


@router.post("/run", dependencies=[Depends(require_admin)])
def run_now():
    if not fcm.configured():
        raise HTTPException(status_code=503, detail="Push is not set up on this server.")
    return push_runner.run_once()
