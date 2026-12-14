"""
Server-side heat-alert check for registered phones (Firebase push).

Every PUSH_CHECK_MINUTES (default 60) while the server is up, and on
POST /push/run, each registered phone's places are checked with the same
/alerts/check logic the app uses, and any alert that phone has not been sent
before is pushed through FCM. Quiet hours (10 PM to 6 AM in the phone's own
time) let only high-priority alerts through, like the app. Results for the
same place and persona are shared between phones within one run.
"""

from __future__ import annotations

import asyncio
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from ..utils import fcm, push_store

QUIET_START, QUIET_END = 22, 6
_run_lock = threading.Lock()
last_run: Dict[str, Any] = {}


# Monitoring follows the person, not just the map: the home city gets
# everything for the person's profile; outside it, where they are now gets only
# heatwave, cold-wave and official warnings; home gets day-wide and night alerts; work (or school, or the
# route) gets the alerts for their exposure hours; other saved places only
# the big ones.
ROLE_KINDS = {
    # Away from the home city: only the big warnings where the person is.
    "here": {"official", "heatwave", "cold_wave", "personal_heat"},
    "home": None,  # all kinds
    "work": {"official", "heatwave", "cold_wave", "personal_heat", "heat_stress", "air_quality"},
    "saved": {"official", "heatwave", "cold_wave"},
}


def wanted(role: Optional[str], kind: Optional[str]) -> bool:
    if not role:
        return True
    kinds = ROLE_KINDS.get(role, ROLE_KINDS["saved"])
    return kinds is None or kind in kinds


def interval_minutes() -> int:
    try:
        return max(15, int(os.getenv("PUSH_CHECK_MINUTES") or 60))
    except ValueError:
        return 60


def is_quiet(utc_offset_min: Optional[int], now_utc: datetime) -> bool:
    local = now_utc + timedelta(minutes=int(utc_offset_min or 0))
    return local.hour >= QUIET_START or local.hour < QUIET_END


def _default_check(lat: float, lon: float, persona: str, cc: Optional[str],
                   heat_limit_c: Optional[float] = None) -> Dict[str, Any]:
    from ..routes.alerts import check_alerts

    return check_alerts(latitude=lat, longitude=lon, persona=persona, country_code=cc, days=3,
                        heat_limit_c=heat_limit_c)


def run_once(
    *,
    check: Callable[[float, float, str, Optional[str]], Dict[str, Any]] = _default_check,
    send: Callable[..., str] = fcm.send,
    now_utc: Optional[datetime] = None,
) -> Dict[str, Any]:
    """Check every registered phone once. Returns a summary."""
    if not _run_lock.acquire(blocking=False):
        return {"skipped": "already running"}
    try:
        now_utc = now_utc or datetime.now(timezone.utc)
        summary = {"devices": 0, "places": 0, "sent": 0, "held_quiet": 0,
                   "errors": 0, "removed": 0}
        cache: Dict[tuple, Optional[Dict[str, Any]]] = {}
        for dev in push_store.list_devices():
            summary["devices"] += 1
            token = dev["token"]
            persona = dev.get("persona") or "general"
            quiet = is_quiet(dev.get("utc_offset_min"), now_utc)
            seen = push_store.sent_ids(token)
            drop = False
            for place in dev.get("places") or []:
                limit = place.get("heat_limit_c")
                key = (round(place["lat"], 2), round(place["lon"], 2), persona,
                       place.get("country_code"), limit)
                if key not in cache:
                    summary["places"] += 1
                    try:
                        args = (place["lat"], place["lon"], persona, place.get("country_code"))
                        cache[key] = (check(*args, heat_limit_c=limit) if limit is not None
                                      else check(*args))
                    except Exception:
                        cache[key] = None
                        summary["errors"] += 1
                result = cache[key]
                if not result:
                    continue
                for a in result.get("alerts") or []:
                    aid = a.get("id")
                    if not aid or aid in seen or not wanted(place.get("role"), a.get("kind")):
                        continue
                    high = a.get("priority") == "high"
                    if quiet and not high:
                        summary["held_quiet"] += 1
                        continue
                    try:
                        status = send(
                            token,
                            f"{place.get('name') or 'WaveWarn'}: {a.get('title', 'Heat alert')}",
                            a.get("body", ""),
                            {"alert_id": aid, "kind": a.get("kind"), "level": a.get("level"),
                             "place": place.get("name"), "priority": a.get("priority")},
                            high=high,
                        )
                    except Exception:
                        status = "error"
                    if status == "ok":
                        push_store.mark_sent(token, aid)
                        seen.add(aid)
                        summary["sent"] += 1
                    elif status == "unregistered":
                        drop = True
                        break
                    else:
                        summary["errors"] += 1
                if drop:
                    break
            if drop:
                push_store.delete_device(token)
                summary["removed"] += 1
        try:
            push_store.prune()
        except Exception:
            pass
        summary["at"] = now_utc.isoformat(timespec="seconds")
        last_run.clear()
        last_run.update(summary)
        return summary
    finally:
        _run_lock.release()


async def loop() -> None:
    """Background task started by the app's lifespan when FCM is configured."""
    await asyncio.sleep(60)  # let the server finish starting
    while True:
        try:
            await asyncio.to_thread(run_once)
        except Exception as e:  # never let the loop die
            print(f"[push] run failed: {type(e).__name__}")
        await asyncio.sleep(interval_minutes() * 60)
