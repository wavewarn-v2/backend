"""
Watch over someone: a daily check-in for an older parent or anyone at risk,
and an alert to their family when they don't answer.

Most heat deaths are older people at home, often alone (Europe 2022: about
seven in ten over 80). What saves them is someone checking: France's town-hall
phone checks, Japan's home visits, Rome's calls to people over 80. So
WaveWarn lets a carer (son, daughter, neighbour, health worker) add a person:

  mode "app"  - the person has WaveWarn on their own phone. At the check-in
                hour they get "Are you okay today?" with one big button.
                If there is no answer after wait_hours, the carer gets a
                high-priority push: "Amma hasn't replied. Please call her."
                "I need help" reaches the carer at once.
  mode "call" - the person has no smartphone. On risky days the carer gets
                "Call Amma today" at the check-in hour, with what to ask.

Risky day ("watch day"): the person's place is at least Yellow today for
them: hot hours above their heat limit (from age, or the limit the carer
set), a hot night, or a very cold night. With every_day on, the check-in
also goes out on ordinary days, which builds the habit.
"""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Dict, Optional

from ..utils import watch_store
from .actions import actions_for
from .briefing import _today_rows

LAST_HOUR = 21  # no check-in prompts or missed-reply alerts after 9 PM local
LEVEL_RANK = {"green": 0, "yellow": 1, "orange": 2, "red": 3}


def local_now(utc_offset_min: Optional[int], now_utc: datetime) -> datetime:
    return now_utc + timedelta(minutes=int(utc_offset_min or 0))


def limit_for(p: Dict[str, Any], place_high: Optional[float] = None) -> float:
    """The watched person's heat limit: what the carer set, else from age."""
    if p.get("heat_limit_c"):
        return float(p["heat_limit_c"])
    from .heat_profile import compute_limit

    return compute_limit(age=p.get("age") or "older", place_high_c=place_high).limit_c


def day_risk(forecast: Dict[str, Any], today: Optional[str], limit_c: float,
             country_code: Optional[str] = None) -> Dict[str, Any]:
    """Today's colour for this person, the reason in plain words, and what to do."""
    from . import evening

    days = [d for d in forecast.get("days") or [] if not today or (d.get("date") or "") >= today]
    if not days:
        return {"level": "green", "text": "No forecast right now.", "actions": [], "kind": None}
    rows = [r for r in _today_rows(days[0]) if 8 <= r["hour"] < 20 and r["feels"] is not None]
    peak = max(rows, key=lambda r: r["feels"], default=None)
    coldest = min(rows, key=lambda r: r["feels"], default=None)
    level, kind, text = "green", None, None
    if peak and peak["feels"] >= limit_c:
        by = peak["feels"] - limit_c
        level = "red" if by >= 5 else "orange" if by >= 2 else "yellow"
        kind = "heatwave"
        hot = [r["hour"] for r in rows if r["feels"] >= limit_c]
        text = (f"Feels up to {peak['feels']:.0f}° today, above their {limit_c:.0f}° limit, "
                f"from {_h(min(hot))} to {_h(max(hot) + 1)}.")
    ev = evening.assess(forecast, today, limit_c)
    night = ev.get("night")
    if night and LEVEL_RANK[night["level"]] > LEVEL_RANK[level]:
        level = night["level"]
        if night["kind"] == "hot_night":
            kind, text = "hot_night", f"Tonight stays hot: no cooler than {night['low_c']:.0f}°."
        else:
            kind, text = "cold_wave", f"Very cold night: feels {night['low_c']:.0f}°."
    elif night and text and night["kind"] == "hot_night":
        text += f" Tonight stays near {night['low_c']:.0f}°."
    if level == "green" and coldest and coldest["feels"] < 5:
        level, kind = "yellow", "cold_wave"
        text = f"Cold day: feels {coldest['feels']:.0f}°."
    if level == "green":
        top = f"up to {peak['feels']:.0f}°" if peak else "mild"
        text = f"An ordinary day for them ({top})."
    return {"level": level, "kind": kind, "text": text,
            "peak_feels_c": round(peak["feels"], 1) if peak else None,
            "limit_c": round(limit_c, 1),
            "actions": actions_for(kind, level, country_code) if kind else []}


def _h(h: int) -> str:
    return f"{(h % 12) or 12} {'AM' if h % 24 < 12 else 'PM'}"


CALL_ASK = "Ask: Is the fan or cooler on? Have you had water? Any dizziness or headache?"


def messages_due(p: Dict[str, Any], risk: Dict[str, Any], now_utc: datetime,
                 checkin: Optional[Dict[str, Any]]) -> list:
    """Which watch messages are due for this person right now.

    Returns a list of (msg_id, to, title, body, data, high) where to is
    'elder' or 'carer'. Pure: the caller sends and marks them."""
    local = local_now(p.get("utc_offset_min"), now_utc)
    date = local.date().isoformat()
    hour = local.hour
    start = int(p.get("checkin_hour") or 9)
    wait = max(1, int(p.get("wait_hours") or 2))
    name = p.get("name") or "They"
    watch_day = p.get("every_day") or risk["level"] != "green"
    out = []
    if not watch_day or hour < start or hour >= LAST_HOUR:
        return out
    level = risk["level"]
    data = {"kind": "watch", "watch_id": p["id"], "level": level, "date": date}
    linked = p.get("mode") == "app" and p.get("elder_token")
    if linked:
        if not checkin:
            out.append((f"ask|{date}", "elder", f"Good morning, {name}. Are you okay today?",
                        f"{risk['text']} Tap to let your family know.",
                        {**data, "action": "checkin"}, False))
        if not checkin and hour >= start + wait:
            out.append((f"miss|{date}", "carer", f"{name} hasn't replied today",
                        f"No answer to the {_h(start)} check-in. Please call {name} now. "
                        f"{risk['text']}", {**data, "action": "missed"}, True))
    elif p.get("carer_token") and risk["level"] != "green":
        first = (risk.get("actions") or [""])[0]
        out.append((f"call|{date}", "carer", f"Call {name} today",
                    f"{risk['text']} {CALL_ASK}" + (f" Remind them: {first}." if first else ""),
                    {**data, "action": "call"}, level == "red"))
    return out


def _default_risk(p: Dict[str, Any]) -> Dict[str, Any]:
    from ..routes.alerts import fetch_inputs

    pl = p["place"]
    _, forecast, today = fetch_inputs(pl["lat"], pl["lon"], pl.get("country_code"))
    hi = None
    for d in forecast.get("days") or []:
        if not today or d.get("date") == today:
            hi = (d.get("daily") or {}).get("max_temperature_c")
            break
    return day_risk(forecast, today, limit_for(p, hi), pl.get("country_code"))


def run(*, send: Callable[..., str], now_utc: Optional[datetime] = None,
        risk: Callable[[Dict[str, Any]], Dict[str, Any]] = _default_risk) -> Dict[str, int]:
    """One pass over every watch. Called from push_runner.run_once."""
    now_utc = now_utc or datetime.now(timezone.utc)
    s = {"watched": 0, "watch_sent": 0, "watch_errors": 0}
    cache: Dict[tuple, Dict[str, Any]] = {}
    for p in watch_store.list_all():
        s["watched"] += 1
        pl = p.get("place") or {}
        if "lat" not in pl:
            continue
        local = local_now(p.get("utc_offset_min"), now_utc)
        if local.hour < int(p.get("checkin_hour") or 9) or local.hour >= LAST_HOUR:
            continue  # nothing can be due: skip the forecast fetch
        key = (round(pl["lat"], 2), round(pl["lon"], 2), p.get("heat_limit_c"), p.get("age"))
        if key not in cache:
            try:
                cache[key] = risk(p)
            except Exception:
                s["watch_errors"] += 1
                continue
        date = local.date().isoformat()
        ci = watch_store.checkin_on(p["id"], date)
        for msg_id, to, title, body, data, high in messages_due(p, cache[key], now_utc, ci):
            if watch_store.was_sent(p["id"], msg_id):
                continue
            if msg_id.startswith("miss|") and not watch_store.was_sent(p["id"], f"ask|{date}"):
                continue  # never alert the family about a question that was never asked
            token = p.get("elder_token") if to == "elder" else p.get("carer_token")
            if not token:
                continue
            try:
                status = send(token, title, body, data, high=high)
            except Exception:
                status = "error"
            if status == "ok":
                watch_store.mark_sent(p["id"], msg_id)
                s["watch_sent"] += 1
            elif status == "unregistered" and to == "elder":
                watch_store.set_elder_token(p["id"], None)
            else:
                s["watch_errors"] += 1
    try:
        watch_store.prune()
    except Exception:
        pass
    return s


def reply_message(p: Dict[str, Any], status: str, local: datetime) -> Optional[tuple]:
    """Push to the carer when the person answers. 'help' is urgent."""
    name = p.get("name") or "They"
    t = local.strftime("%I:%M %p").lstrip("0")
    if status == "help":
        return (f"{name} needs help", f"{name} pressed 'I need help' at {t}. Call them now. "
                "If you can't reach them, ask a neighbour to check or call an ambulance.", True)
    if status == "ok":
        return (f"{name} is okay", f"{name} checked in at {t}.", False)
    return None
