"""
Rider mode: delivery and gig riders work when the orders come (lunch and
dinner), not when it's cool, so "go out early" doesn't help them. Instead,
for the hours they actually ride, WaveWarn says hour by hour how risky the
ride is and what to do:

  heat      - feels-like against the rider's own limit (safe_hours on a
              two-wheeler), with shade breaks that get longer as it gets hotter
  lightning - thunderstorm: stop and shelter in a building
  rain      - slippery roads; heavy rain: low roads and underpasses can flood
  wind/fog  - strong gusts or fog: slow down, lights on
  air       - polluted air: wear a mask
  snow/ice  - snow or freezing rain: icy roads, avoid riding if you can
  cold      - cold hours, made colder by the ride's own wind: layers, gloves

Each shift gets one plain verdict (ok / care / avoid), a short summary, a
break plan and the kit to carry. General guidance, not medical advice.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional, Sequence, Tuple

from .briefing import _num, _today_rows, hour_label, wind_chill
from .safe_hours import RANK, judge_hour

DEFAULT_SHIFTS = "11-15,18-23"
SHIFT_NAMES = [((5, 11), "Morning"), ((11, 16), "Lunch"), ((16, 18), "Afternoon"),
               ((18, 24), "Dinner")]
STORM = {95, 96, 99}
HEAVY = {65, 82}
RAIN = {51, 53, 55, 61, 63, 80, 81}
ICE = {56, 57, 66, 67}
SNOW = {71, 73, 75, 77, 85, 86}
FOG = {45, 48}
WIND_KMH = 45
RAIN_PROB = 60       # a rainy hour by chance alone, when the code says only cloud
RIDE_WIND_KMH = 25   # the wind a rider makes at town speed
COLD_CARE_C, COLD_AVOID_C = 10.0, 3.0

BREAKS = {
    "ok": "Drink water every hour",
    "care": "Take a 10-minute shade break every 45 minutes and drink a cup of water",
    "avoid": "Take a 15-minute shade break every 30 minutes. Stop if dizzy or your head hurts",
}
COLD_BREAKS = {
    "care": "Warm up indoors for 10 minutes every hour. A hot drink helps",
    "avoid": "Warm up indoors for 10 minutes every 30 minutes. Stop if your hands go numb",
}


def parse_shifts(text: Optional[str]) -> List[Tuple[int, int]]:
    """'11-15,18-23' -> [(11, 15), (18, 23)]. Bad parts are skipped."""
    out = []
    for part in (text or DEFAULT_SHIFTS).split(","):
        try:
            a, b = (int(x) for x in part.strip().split("-"))
        except ValueError:
            continue
        if 0 <= a < b <= 24:
            out.append((a, b))
    return out[:4] or parse_shifts(DEFAULT_SHIFTS)


def shift_name(a: int, b: int) -> str:
    mid = (a + b) / 2
    for (lo, hi), name in SHIFT_NAMES:
        if lo <= mid < hi:
            return name
    return "Night"


def ride_chill(row: Dict[str, Any]) -> Optional[float]:
    """Feels-like on a moving two-wheeler: the ride adds its own wind."""
    w = row["h"].get("weather") or {}
    t = _num(w.get("temperature_c"))
    if t is None or t > 10:
        return None
    return wind_chill(t, (_num(w.get("wind_speed_kmh")) or 0) + RIDE_WIND_KMH)


def judge_ride(row: Dict[str, Any], limit) -> Dict[str, Any]:
    h = judge_hour(row, limit, activity="travel", travel_mode="two_wheeler")
    w = row["h"].get("weather") or {}
    code = w.get("weather_code")
    prob = _num(w.get("precipitation_probability_percent"))
    wind = _num(w.get("wind_speed_kmh"))
    # Heat and cold reasons are rebuilt below, so drop judge_hour's own.
    reasons = [r for r in h.reasons if "Thunderstorm" not in r and r != "Rain likely"
               and not r.startswith("Feels")]
    heat_kind = "ok"
    if any(r.startswith("Feels") and "limit" in r for r in h.reasons) or (
            limit is None and any(r.startswith("Feels") and "cold" not in r for r in h.reasons)):
        heat_kind = h.kind if h.kind != "ok" else "care"
        reasons = [r for r in h.reasons if r.startswith("Feels") and "cold" not in r] + reasons
    kind = heat_kind
    if h.air and h.air in h.reasons:  # very polluted air: judge_hour made it 'care'
        kind = max(kind, "care", key=RANK.get)
    flags: List[str] = []

    def worse(k: str, why: str, flag: str) -> None:
        nonlocal kind
        if RANK[k] > RANK[kind]:
            kind = k
        reasons.append(why)
        flags.append(flag)

    # Cold, with the ride's own wind.
    chill = ride_chill(row)
    feels = h.feels
    cold_kind = "ok"
    cold_lim = getattr(limit, "cold", None)
    care_c = cold_lim.limit_c if cold_lim else COLD_CARE_C
    avoid_c = cold_lim.avoid_c if cold_lim else COLD_AVOID_C
    if chill is None and feels is not None and feels < care_c:
        chill = feels  # a mild-day limit above 10°: no wind chill, just the air
    if chill is not None and chill < care_c:
        cold_kind = "avoid" if chill < avoid_c else "care"
        worse(cold_kind, f"Feels {chill:.0f}° on the bike, {'very cold' if cold_kind == 'avoid' else 'cold'}",
              "cold")
        feels = chill

    if code in STORM:
        worse("avoid", "Lightning: stop and shelter in a building, not under a tree", "lightning")
    elif code in ICE:
        worse("avoid", "Freezing rain: roads turn to ice. Don't ride if you can avoid it", "ice")
    elif code in SNOW:
        worse("avoid", "Snow: icy, slippery roads. Ride very slowly or don't ride", "snow")
    elif code in HEAVY:
        worse("avoid", "Heavy rain: low roads and underpasses can flood", "flood")
    elif (code in RAIN and (prob is None or prob >= 50)) or (prob is not None and prob >= RAIN_PROB):
        worse("care", "Rain: slippery roads, ride slower and brake early", "rain")
    if wind is not None and wind >= WIND_KMH:
        worse("care", f"Strong gusts ({wind:.0f} km/h)", "wind")
    if code in FOG:
        worse("care", "Fog: lights on and slow down", "fog")
    if h.air and any(x in (h.air or "").lower() for x in ("very", "polluted", "hazard")):
        flags.append("air")
    return {**h.to_dict(), "kind": kind, "reasons": reasons, "flags": flags,
            "feels_like_c": feels, "heat_kind": heat_kind, "cold_kind": cold_kind,
            "break": COLD_BREAKS[cold_kind] if cold_kind != "ok" else BREAKS[heat_kind]}


def _shift(hours: Sequence[Dict[str, Any]], a: int, b: int) -> Dict[str, Any]:
    span = f"{hour_label(a)} to {hour_label(b % 24)}"
    if not hours:
        return {"name": shift_name(a, b), "start": a, "end": b, "span": span, "status": "ok",
                "summary": "No forecast for these hours.", "breaks": BREAKS["ok"], "hours": []}
    status = max((h["kind"] for h in hours), key=RANK.get)
    heat = max((h["heat_kind"] for h in hours), key=RANK.get)
    cold = max((h["cold_kind"] for h in hours), key=RANK.get)
    parts = []
    hot_feels = [h["feels_like_c"] for h in hours
                 if h["heat_kind"] != "ok" and h.get("feels_like_c") is not None]
    cold_feels = [h["feels_like_c"] for h in hours
                  if h["cold_kind"] != "ok" and h.get("feels_like_c") is not None]
    if hot_feels:
        parts.append(f"Feels up to {max(hot_feels):.0f}°")
    if cold_feels:
        parts.append(f"Feels as cold as {min(cold_feels):.0f}° on the bike")
    for flag, word in (("lightning", "Lightning"), ("ice", "Freezing rain"), ("snow", "Snow"),
                       ("flood", "Heavy rain"), ("rain", "Rain"),
                       ("wind", "Strong gusts"), ("fog", "Fog")):
        hrs = [h["hour"] for h in hours if flag in h["flags"]]
        if hrs:
            parts.append(f"{word} {hour_label(min(hrs))} to {hour_label((max(hrs) + 1) % 24)}")
    if any("air" in h["flags"] for h in hours):
        parts.append("Polluted air: wear a mask")
    if not parts:
        parts.append("Good riding weather")
    breaks = COLD_BREAKS[cold] if cold != "ok" and heat == "ok" else BREAKS[heat]
    return {"name": shift_name(a, b), "start": a, "end": b, "span": span, "status": status,
            "summary": ". ".join(parts) + ".", "breaks": breaks, "hours": list(hours)}


def kit(shifts: Sequence[Dict[str, Any]]) -> List[str]:
    hours = [h for s in shifts for h in s["hours"]]
    flags = {f for h in hours for f in h["flags"]}
    hot = any(h["heat_kind"] != "ok" for h in hours)
    cold = any(h["cold_kind"] != "ok" for h in hours)
    out = ["A full 1-litre water bottle"]
    if hot:
        out += ["ORS sachet or salt and sugar for your water", "A wet cloth for your neck"]
    if flags & {"rain", "flood", "lightning"}:
        out.append("Raincoat, and a plastic bag for your phone")
    if flags & {"snow", "ice"}:
        out.append("Waterproof boots with grip, and keep your lights on")
    if "fog" in flags:
        out.append("A bright or reflective jacket")
    if "air" in flags:
        out.append("An N95 mask")
    if cold:
        out.append("Warm layers, windproof jacket, gloves and something over your ears")
    return out


def build(*, forecast: Dict[str, Any], today: Optional[str], limit_for_day,
          shifts: Optional[str] = None, days: int = 2) -> Dict[str, Any]:
    windows = parse_shifts(shifts)
    fc_days = forecast.get("days") or []
    if today:
        fc_days = [d for d in fc_days if (d.get("date") or "") >= today] or fc_days
    out_days = []
    for i, d in enumerate(fc_days[:max(1, min(days, 3))]):
        lim = limit_for_day(i, _num((d.get("daily") or {}).get("max_temperature_c")))
        rows = {r["hour"]: r for r in _today_rows(d)}
        day_shifts = []
        for a, b in windows:
            hrs = [judge_ride(rows[hh], lim) for hh in range(a, b) if hh in rows]
            day_shifts.append(_shift(hrs, a, b))
        out_days.append({
            "date": d.get("date"),
            "label": "Today" if i == 0 else "Tomorrow" if i == 1 else None,
            "limit_c": round(lim.limit_c, 1) if lim else None,
            "status": max((s["status"] for s in day_shifts), key=RANK.get, default="ok"),
            "shifts": day_shifts,
            "kit": kit(day_shifts),
        })
    return {"shifts": [list(w) for w in windows], "days": out_days,
            "platform_tip": ("If your app lets you, pause orders during the worst hours, and "
                             "ask your platform about heat breaks, water points and rest areas.")}
