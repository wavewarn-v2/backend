# src/wavewarn/routes/admin_status.py
import os

from fastapi import APIRouter, Depends

from ..utils.admin_auth import require_admin
from ..utils.cache import wx_cache, aq_cache

router = APIRouter(
    prefix="/admin",
    tags=["admin"],
    dependencies=[Depends(require_admin)],
)


@router.get("/status")
def status():
    return {
        "ok": True,
        "env": {
            "WEATHER_PROVIDER_PREFER": os.getenv("WEATHER_PROVIDER_PREFER", "auto"),
            "OWM_MAX_PER_MINUTE": os.getenv("OWM_MAX_PER_MINUTE", "50"),
            "OWM_API_KEY_set": bool(os.getenv("OWM_API_KEY")),
            "WAQI_TOKEN_set": bool(os.getenv("WAQI_TOKEN")),
            "OPENAQ_API_KEY_set": bool(os.getenv("OPENAQ_API_KEY")),
        },
        "cache": {
            "weather": wx_cache.stats(),
            "air": aq_cache.stats(),
        },
    }
