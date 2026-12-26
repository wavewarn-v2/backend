"""
Evening warning: is tonight going to stay hot (or get very cold), and are
several hot days coming in a row?

Hot nights kill more than hot afternoons: when a room never cools down the
body never recovers, and the damage adds up over a run of hot days. So the
push runner sends one short message in the evening (6 to 9 PM local), early
enough to get ready before bed.

Tonight = 9 PM to 6 AM, from today's late hours and tomorrow's early hours.
  hot night       - the coolest hour stays at or above 28°C (yellow),
                    30°C (orange) or 32°C (red); four or more nights in a
                    row at or above the yellow line lift it one colour
  very cold night - the coldest hour (with wind chill) falls under 5°C
                    (yellow), 2°C (orange) or -2°C (red)
Run of hot days = 3 or more of the next 5 days that feel at or above the
person's own heat limit at their peak (39° when no limit is known).
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .actions import actions_for
from .briefing import _today_rows

HOT_NIGHT = [(32.0, "red"), (30.0, "orange"), (28.0, "yellow")]
COLD_NIGHT = [(-2.0, "red"), (2.0, "orange"), (5.0, "yellow")]
DEFAULT_LIMIT_C = 39.0
RUN_DAYS, RUN_WINDOW = 3, 5
UP = {"yellow": "orange", "orange": "red", "red": "red"}


def _night_rows(days: List[Dict[str, Any]], i: int) -> List[Dict[str, Any]]:
    """Hours of the night after day i: 9 PM to midnight, then midnight to 6 AM."""
    late = [r for r in _today_rows(days[i]) if r["hour"] >= 21] if i < len(days) else []
    early = [r for r in _today_rows(days[i + 1]) if r["hour"] < 6] if i + 1 < len(days) else []
    return late + early


def night_low(days: List[Dict[str, Any]], i: int) -> Optional[float]:
    vals = [r["temp"] for r in _night_rows(days, i) if r["temp"] is not None]
    return min(vals) if vals else None


def night_low_feels(days: List[Dict[str, Any]], i: int) -> Optional[float]:
    vals = [r["feels"] for r in _night_rows(days, i) if r["feels"] is not None]
    return min(vals) if vals else None


def _level(value: Optional[float], table, hot: bool) -> Optional[str]:
    if value is None:
        return None
    for line, lv in table:
        if (value >= line) if hot else (value < line):
            return lv
    return None


def hot_days(days: List[Dict[str, Any]], limit_c: float) -> List[str]:
    """Dates in the next RUN_WINDOW days whose daytime peak feels at or above the limit."""
    out = []
    for d in days[:RUN_WINDOW]:
        peak = max((r["feels"] for r in _today_rows(d)
                    if r["feels"] is not None and 9 <= r["hour"] < 19), default=None)
        if peak is not None and peak >= limit_c:
            out.append(d.get("date"))
    return out


def assess(forecast: Dict[str, Any], today: Optional[str],
           limit_c: Optional[float] = None) -> Dict[str, Any]:
    """Tonight and the coming run of days, for one place."""
    days = [d for d in forecast.get("days") or [] if not today or (d.get("date") or "") >= today]
    if not days:
        return {"date": today, "night": None, "run": None}
    lim = float(limit_c) if limit_c is not None else DEFAULT_LIMIT_C

    low = night_low(days, 0)
    low_feels = night_low_feels(days, 0)
    night = None
    hot_lv = _level(low, HOT_NIGHT, hot=True)
    cold_lv = _level(low_feels, COLD_NIGHT, hot=False)
    if hot_lv:
        streak = 1
        for i in range(1, 4):
            lv = _level(night_low(days, i), HOT_NIGHT, hot=True)
            if not lv:
                break
            streak += 1
        if streak >= 4:
            hot_lv = UP[hot_lv]
        night = {"kind": "hot_night", "level": hot_lv, "low_c": round(low, 1),
                 "nights_in_a_row": streak}
    elif cold_lv:
        night = {"kind": "cold_night", "level": cold_lv, "low_c": round(low_feels, 1)}

    hot = hot_days(days, lim)
    run = None
    if len(hot) >= RUN_DAYS:
        run = {"days": len(hot), "dates": hot, "limit_c": round(lim, 1),
               "level": "red" if len(hot) >= 5 else "orange"}
    return {"date": days[0].get("date"), "night": night, "run": run}


def evening_message(a: Dict[str, Any], country_code: Optional[str] = None) -> Optional[Dict[str, Any]]:
    """Push text for the evening, or None when the night is fine and no hot run is coming."""
    night, run = a.get("night"), a.get("run")
    if not night and not run:
        return None
    parts: List[str] = []
    if night and night["kind"] == "hot_night":
        title = f"Hot night tonight: no cooler than {night['low_c']:.0f}°"
        row = night.get("nights_in_a_row") or 1
        if row >= 2:
            parts.append(f"{row} hot nights in a row, so the body can't recover.")
        kind, level = "hot_night", night["level"]
    elif night:
        title = f"Very cold night tonight: feels {night['low_c']:.0f}°"
        kind, level = "cold_wave", night["level"]
    else:
        title = f"{run['days']} hot days in the next {RUN_WINDOW}"
        kind, level = "heatwave", run["level"]
    if run and night:
        parts.append(f"{run['days']} of the next {RUN_WINDOW} days will feel above your "
                     f"{run['limit_c']:.0f}° limit.")
    elif run:
        parts.append(f"They will feel above your {run['limit_c']:.0f}° limit. "
                     "Plan cool rest for each afternoon and check on older relatives.")
    steps = actions_for(kind, level, country_code)
    if steps:
        parts.append(f"Tonight: {steps[0]}.")
    return {"title": title, "body": " ".join(parts).strip(), "kind": kind, "level": level,
            "actions": steps}
