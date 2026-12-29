"""
Server-side heat-alert check for registered phones (Firebase push).

Every PUSH_CHECK_MINUTES (default 60) while the server is up, and on
POST /push/run, each registered phone's places are checked with the same
/alerts/check logic the app uses, and any alert that phone has not been sent
before is pushed through FCM. Quiet hours (10 PM to 6 AM in the phone's own
time) let only high-priority alerts through, like the app. Results for the
same place and persona are shared between phones within one run.

Once a day, in the morning (6 to 10 AM in the phone's own time), a phone
whose home, current place or work has hours to avoid that day also gets
"Today's safe hours": when to avoid being out, and when it is safe
(heatwave/safe_hours.py, judged against the person's own heat limit).

In the evening (6 to 9 PM local) a phone whose home or current place has a
hot night, a very cold night or a run of hot days coming gets one short
warning (heatwave/evening.py), early enough to get ready before bed.

Every run also handles "Watch over someone" (heatwave/watch.py): the daily
check-in for watched people and the alert to their family if no reply.
"""

from __future__ import annotations

import asyncio
import os
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, List, Optional

from ..utils import fcm, push_store

QUIET_START, QUIET_END = 22, 6
PLAN_HOURS = (6, 10)  # local hours the morning "safe hours" message may go out
PLAN_ROLES = ("home", "here", "work")
EVENING_HOURS = (18, 21)  # local hours the evening warning may go out
EVENING_ROLES = ("home", "here")
_run_lock = threading.Lock()
last_run: Dict[str, Any] = {}


# Monitoring follows the person, not just the map: the home city gets
# everything for the person's profile; outside it, where they are now gets only
# heatwave, cold-wave and official warnings; home gets day-wide and night alerts; work (or school, or the
# route) gets the alerts for their exposure hours; other saved places only
# the big ones.
ROLE_KINDS = {
    # Away from the home city: only the big warnings where the person is.
    "here": {"official", "heatwave", "cold_wave", "personal_heat", "personal_cold", "storm", "snow"},
    "home": None,  # all kinds
    "work": {"official", "heatwave", "cold_wave", "personal_heat", "personal_cold", "heat_stress", "air_quality",
             "storm", "heavy_rain", "snow", "wind"},
    "saved": {"official", "heatwave", "cold_wave"},
}


def wanted(role: Optional[str], kind: Optional[str]) -> bool:
    if not role:
        return True
    kinds = ROLE_KINDS.get(role, ROLE_KINDS["saved"])
    return kinds is None or kind in kinds


def with_action(a: Dict[str, Any]) -> str:
    """The alert text plus its first fixed action, so every push says what to do."""
    body = (a.get("body") or "").strip()
    steps = a.get("actions") or []
    if steps and steps[0].lower() not in body.lower():
        body = f"{body} Now: {steps[0]}.".strip()
    return body


def interval_minutes() -> int:
    try:
        return max(15, int(os.getenv("PUSH_CHECK_MINUTES") or 60))
    except ValueError:
        return 60


def is_quiet(utc_offset_min: Optional[int], now_utc: datetime) -> bool:
    local = now_utc + timedelta(minutes=int(utc_offset_min or 0))
    return local.hour >= QUIET_START or local.hour < QUIET_END


def _default_check(lat: float, lon: float, persona: str, cc: Optional[str],
                   heat_limit_c: Optional[float] = None,
                   cold_limit_c: Optional[float] = None) -> Dict[str, Any]:
    from ..routes.alerts import check_alerts

    return check_alerts(latitude=lat, longitude=lon, persona=persona, country_code=cc, days=3,
                        heat_limit_c=heat_limit_c, cold_limit_c=cold_limit_c)


def _default_plan(lat: float, lon: float, cc: Optional[str],
                  heat_limit_c: float) -> Optional[Dict[str, Any]]:
    """Today's safe-hours plan for a place, judged against a stored limit."""
    from ..routes.alerts import fetch_inputs
    from .heat_profile import BASE_LIMIT_C, HeatLimit
    from . import safe_hours

    _, forecast, today = fetch_inputs(lat, lon, cc)
    lim = HeatLimit(limit_c=float(heat_limit_c), base_c=BASE_LIMIT_C)
    out = safe_hours.build(forecast=forecast, today=today, limit_for_day=lambda i, h: lim, days=1)
    return (out.get("days") or [None])[0]


def _default_evening(lat: float, lon: float, cc: Optional[str],
                     heat_limit_c: Optional[float]) -> Optional[Dict[str, Any]]:
    from ..routes.alerts import fetch_inputs
    from . import evening

    _, forecast, today = fetch_inputs(lat, lon, cc)
    return evening.evening_message(evening.assess(forecast, today, heat_limit_c), cc)


def evening_due(utc_offset_min: Optional[int], now_utc: datetime) -> Optional[str]:
    local = now_utc + timedelta(minutes=int(utc_offset_min or 0))
    if EVENING_HOURS[0] <= local.hour < EVENING_HOURS[1]:
        return local.date().isoformat()
    return None


def plan_due(utc_offset_min: Optional[int], now_utc: datetime) -> Optional[str]:
    """The phone's local date if it is morning there, else None."""
    local = now_utc + timedelta(minutes=int(utc_offset_min or 0))
    if PLAN_HOURS[0] <= local.hour < PLAN_HOURS[1]:
        return local.date().isoformat()
    return None


def run_once(
    *,
    check: Callable[[float, float, str, Optional[str]], Dict[str, Any]] = _default_check,
    send: Callable[..., str] = fcm.send,
    now_utc: Optional[datetime] = None,
    plan: Callable[..., Optional[Dict[str, Any]]] = _default_plan,
    evening: Callable[..., Optional[Dict[str, Any]]] = _default_evening,
    watch_risk: Optional[Callable[[Dict[str, Any]], Dict[str, Any]]] = None,
) -> Dict[str, Any]:
    """Check every registered phone once. Returns a summary."""
    if not _run_lock.acquire(blocking=False):
        return {"skipped": "already running"}
    try:
        now_utc = now_utc or datetime.now(timezone.utc)
        summary = {"devices": 0, "places": 0, "sent": 0, "held_quiet": 0,
                   "errors": 0, "removed": 0, "plans": 0, "evenings": 0}
        cache: Dict[tuple, Optional[Dict[str, Any]]] = {}
        plan_cache: Dict[tuple, Optional[Dict[str, Any]]] = {}
        evening_cache: Dict[tuple, Optional[Dict[str, Any]]] = {}
        for dev in push_store.list_devices():
            summary["devices"] += 1
            token = dev["token"]
            persona = dev.get("persona") or "general"
            quiet = is_quiet(dev.get("utc_offset_min"), now_utc)
            seen = push_store.sent_ids(token)
            drop = False
            for place in dev.get("places") or []:
                limit = place.get("heat_limit_c")
                cold = place.get("cold_limit_c")
                key = (round(place["lat"], 2), round(place["lon"], 2), persona,
                       place.get("country_code"), limit, cold)
                if key not in cache:
                    summary["places"] += 1
                    try:
                        args = (place["lat"], place["lon"], persona, place.get("country_code"))
                        extra = {k: v for k, v in (("heat_limit_c", limit),
                                                   ("cold_limit_c", cold)) if v is not None}
                        cache[key] = check(*args, **extra)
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
                            with_action(a),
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
            if not drop:
                status = _send_plan(dev, token, seen, now_utc, plan, plan_cache, send, summary)
                drop = status == "unregistered"
            if not drop:
                status = _send_evening(dev, token, seen, now_utc, evening, evening_cache, send,
                                       summary)
                drop = status == "unregistered"
            if drop:
                push_store.delete_device(token)
                summary["removed"] += 1
        try:
            push_store.prune()
        except Exception:
            pass
        try:
            from . import watch

            kw = {"risk": watch_risk} if watch_risk else {}
            summary.update(watch.run(send=send, now_utc=now_utc, **kw))
        except Exception as e:
            summary["watch_failed"] = type(e).__name__
        summary["at"] = now_utc.isoformat(timespec="seconds")
        last_run.clear()
        last_run.update(summary)
        return summary
    finally:
        _run_lock.release()


def _send_plan(dev, token, seen, now_utc, plan, plan_cache, send, summary) -> Optional[str]:
    """At most one "Today's safe hours" message per phone per day."""
    from .safe_hours import morning_message

    local_date = plan_due(dev.get("utc_offset_min"), now_utc)
    if not local_date:
        return None
    places = [p for p in dev.get("places") or []
              if p.get("role") in PLAN_ROLES and p.get("heat_limit_c") is not None]
    places.sort(key=lambda p: PLAN_ROLES.index(p["role"]))
    for place in places:
        pid = f"{round(place['lat'], 2)},{round(place['lon'], 2)}|plan|{local_date}"
        if any(s.endswith(f"|plan|{local_date}") for s in seen):
            return None  # already sent today for some place
        key = (round(place["lat"], 2), round(place["lon"], 2), place.get("country_code"),
               place["heat_limit_c"])
        if key not in plan_cache:
            try:
                plan_cache[key] = plan(place["lat"], place["lon"], place.get("country_code"),
                                       place["heat_limit_c"])
            except Exception:
                plan_cache[key] = None
                summary["errors"] += 1
        msg = morning_message(plan_cache[key]) if plan_cache[key] else None
        if not msg:
            continue
        try:
            status = send(token, f"{place.get('name') or 'Today'}: {msg['title']}", msg["body"],
                          {"alert_id": pid, "kind": "safe_hours", "level": "yellow",
                           "place": place.get("name"), "priority": "normal"}, high=False)
        except Exception:
            status = "error"
        if status == "ok":
            push_store.mark_sent(token, pid)
            seen.add(pid)
            summary["plans"] += 1
            summary["sent"] += 1
        elif status != "unregistered":
            summary["errors"] += 1
        return status
    return None


def _send_evening(dev, token, seen, now_utc, evening, cache, send, summary) -> Optional[str]:
    """At most one evening warning per phone per day."""
    local_date = evening_due(dev.get("utc_offset_min"), now_utc)
    if not local_date or any(s.endswith(f"|evening|{local_date}") for s in seen):
        return None
    places = [p for p in dev.get("places") or [] if (p.get("role") or "home") in EVENING_ROLES]
    places.sort(key=lambda p: EVENING_ROLES.index(p.get("role") or "home"))
    for place in places[:2]:
        key = (round(place["lat"], 2), round(place["lon"], 2), place.get("country_code"),
               place.get("heat_limit_c"))
        if key not in cache:
            try:
                cache[key] = evening(place["lat"], place["lon"], place.get("country_code"),
                                     place.get("heat_limit_c"))
            except Exception:
                cache[key] = None
                summary["errors"] += 1
        msg = cache[key]
        if not msg:
            continue
        pid = f"{round(place['lat'], 2)},{round(place['lon'], 2)}|evening|{local_date}"
        try:
            status = send(token, f"{place.get('name') or 'Tonight'}: {msg['title']}", msg["body"],
                          {"alert_id": pid, "kind": msg.get("kind") or "hot_night",
                           "level": msg.get("level"), "place": place.get("name"),
                           "priority": "normal"}, high=msg.get("level") == "red")
        except Exception:
            status = "error"
        if status == "ok":
            push_store.mark_sent(token, pid)
            seen.add(pid)
            summary["evenings"] += 1
            summary["sent"] += 1
        elif status != "unregistered":
            summary["errors"] += 1
        return status
    return None


async def loop() -> None:
    """Background task started by the app's lifespan when FCM is configured."""
    await asyncio.sleep(60)  # let the server finish starting
    while True:
        try:
            await asyncio.to_thread(run_once)
        except Exception as e:  # never let the loop die
            print(f"[push] run failed: {type(e).__name__}")
        await asyncio.sleep(interval_minutes() * 60)
