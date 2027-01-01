"""A short, place-specific account of the coming days.

The heatwave status alone reads the same everywhere ("no sustained
heatwave"). This turns the place's own numbers into two or three plain
sentences: how hot, compared with normal, the hottest day, the nights and
the trend, so two places never get the same text unless their weather is
the same.
"""
from __future__ import annotations

from datetime import date
from typing import Any, Dict, List, Optional

HARD_TIERS = {"high", "very_high", "extreme", "danger", "extreme_danger"}


def _r(x: float) -> int:
    return int(x + 0.5) if x >= 0 else -int(-x + 0.5)


def _day(d: str, today: Optional[str]) -> str:
    try:
        dt = date.fromisoformat(d)
    except (TypeError, ValueError):
        return d or ""
    if today and d == today:
        return "today"
    try:
        if today and (dt - date.fromisoformat(today)).days == 1:
            return "tomorrow"
    except ValueError:
        pass
    return dt.strftime("%a %d %b").replace(" 0", " ")


def _hour(h: Optional[int]) -> Optional[str]:
    if h is None:
        return None
    h = int(h) % 24
    if h == 0:
        return "midnight"
    if h == 12:
        return "noon"
    return f"{h % 12} {'AM' if h < 12 else 'PM'}"


def place_story(daily: List[Dict[str, Any]], today: Optional[str] = None) -> str:
    days = [d for d in daily or [] if d.get("max_temperature_c") is not None]
    if not days:
        return ""
    today = today or days[0].get("date")
    n = len(days)
    highs = [float(d["max_temperature_c"]) for d in days]
    lows = [float(d["min_temperature_c"]) for d in days if d.get("min_temperature_c") is not None]
    out: List[str] = []

    span = f"the next {n} days" if n > 1 else "today"
    lo, hi = _r(min(highs)), _r(max(highs))
    first = f"Highs of {lo}°" if lo == hi else f"Highs of {lo}° to {hi}°"
    first += f" over {span}"
    normals = [d.get("heatwave", {}).get("normal_max_c") for d in days]
    deps = [float(d["max_temperature_c"]) - float(nm) for d, nm in zip(days, normals) if nm is not None]
    if deps:
        avg_dep = sum(deps) / len(deps)
        usual = _r(sum(float(x) for x in normals if x is not None) / len(deps))
        if avg_dep >= 1.5:
            first += f", about {_r(avg_dep)}° warmer than the usual {usual}° here for this time of year"
        elif avg_dep <= -1.5:
            first += f", about {_r(-avg_dep)}° cooler than the usual {usual}° here for this time of year"
        else:
            first += f", close to the usual {usual}° here for this time of year"
    out.append(first + ".")

    peak = max(days, key=lambda d: (float(d.get("max_heat_index_c") or d["max_temperature_c"]),
                                    float(d["max_temperature_c"])))
    feels = peak.get("max_heat_index_c")
    when = _hour(peak.get("peak_hour"))
    word = "Warmest" if float(peak["max_temperature_c"]) < 16 else "Hottest"
    s = f"{word} {_day(peak.get('date'), today)}: {_r(float(peak['max_temperature_c']))}°"
    if (feels is not None and _r(float(feels)) > _r(float(peak["max_temperature_c"]))
            and float(feels) <= 60):
        s += f", feeling like {_r(float(feels))}°"
    if when:
        s += f" around {when}"
    out.append(s + ".")

    hard = [d for d in days if str(d.get("daytime_peak_tier") or "").lower() in HARD_TIERS]
    if hard:
        if len(hard) == 1:
            out.append(f"Heat is hard on the body on {_day(hard[0].get('date'), today)}.")
        else:
            out.append(f"Heat is hard on the body on {len(hard)} of the {n} days.")

    if lows:
        nlo, nhi = _r(min(lows)), _r(max(lows))
        rng = f"{nlo}°" if nlo == nhi else f"{nlo}° to {nhi}°"
        warm = [d for d in days if (d.get("min_temperature_c") or 0) >= 28
                or (d.get("heatwave", {}).get("min_departure_c") or 0) >= 4.5]
        if len(warm) >= 2:
            out.append(f"Nights stay warm ({rng}), so the body gets little rest from the heat.")
        elif min(lows) <= 12:
            out.append(f"Nights get cold ({rng}): keep a warm layer for early mornings.")
        else:
            out.append(f"Nights cool to {rng}.")

    if n >= 6:
        a = sum(highs[:3]) / 3
        b = sum(highs[-3:]) / 3
        if b - a >= 2:
            out.append(f"It gets warmer later in the period (about {_r(b - a)}° by the end).")
        elif a - b >= 2:
            out.append(f"It cools later in the period (about {_r(a - b)}° by the end).")
        else:
            out.append("Little change from day to day.")
    return " ".join(out)
