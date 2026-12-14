# src/wavewarn/utils/openmeteo_time.py
"""
Helpers for Open-Meteo style hourly payloads requested with timezone=auto.

Hourly timestamps are NAIVE LOCAL times ("2026-12-01T14:00") and the response
carries `utc_offset_seconds`. Index 0 is midnight local time of today - NOT the
current hour. Code that wants "now" must look the hour up with these helpers.
"""
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, Optional


def local_now(js: Dict[str, Any], now_utc: Optional[datetime] = None) -> datetime:
    """Current local wall-clock time (naive) at the forecast location."""
    now_utc = now_utc or datetime.now(timezone.utc)
    offset = int(js.get("utc_offset_seconds") or 0)
    return (now_utc + timedelta(seconds=offset)).replace(tzinfo=None)


def local_today_iso(js: Dict[str, Any], now_utc: Optional[datetime] = None) -> str:
    """Today's date (YYYY-MM-DD) at the forecast location."""
    return local_now(js, now_utc).date().isoformat()


def current_hour_index(js: Dict[str, Any], now_utc: Optional[datetime] = None) -> int:
    """Index of the current local hour in js['hourly']['time'] (0 if not found)."""
    times = (js.get("hourly") or {}).get("time") or []
    key = local_now(js, now_utc).strftime("%Y-%m-%dT%H:00")
    try:
        return times.index(key)
    except ValueError:
        return 0
