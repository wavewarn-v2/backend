"""
Personal briefing: everything one person needs for one place, in one answer.

Used by GET /me/briefing (the app's "For me" tab) and by monitoring.

It decides the day's MODE from the real numbers, so guidance follows the
weather instead of repeating one text:
  heat - heatwave colour above green, or hot hours in this person's day
  cold - cold-wave colour above green, or cold nights / cold daytime
  mild - neither
and builds the steps from what is actually happening (heat, cold, UV, rain,
wind, air, hot or cold night), filtered for the persona.

Every sentence here is a rule-based fallback; utils/ai_text.py may replace
the headline and hour lines with AI wording built from the same facts.
"""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from .heat_profile import HeatLimit
from .personas import AQ_TIER_RANK, LEVEL_RANK, Persona, advice_for, emergency_number, heat_stress_tier

HOT_FEELS_C = 32.0       # an hour this warm (feels-like) counts as hot
VERY_HOT_FEELS_C = 38.0
WARM_FEELS_C = 28.0      # 28-32 feels warm, not "comfortable"
COOL_FEELS_C = 18.0      # 12-18 feels cool
COLD_FEELS_C = 12.0      # an hour this cool (feels-like) counts as cold
VERY_COLD_FEELS_C = 5.0
COLD_NIGHT_C = 10.0
HOT_NIGHT_C = 28.0


COLD_STEPS = {
    "yellow": ["Cold nights ahead: wear layers and cover head and feet after dark.",
               "Keep babies and older people warm at night."],
    "orange": ["Cold wave: stay indoors in the early morning if you can.",
               "Cover head, hands and feet when you go out.",
               "Check on older neighbours.",
               "Keep a window open a little in any room with a heater."],
    "red": ["Severe cold wave: avoid going out at night and in the early morning.",
            "Shivering, numb skin or confusion are danger signs: get warm and get help.",
            "Wear several layers, a cap and socks, even indoors."],
}

AIR_WORDS = {
    # category (either scale) -> (word, what it means, colour key)
    "good": ("Clean air", "Fine for everyone.", "good"),
    "satisfactory": ("Fairly clean air", "Fine for most people.", "good"),
    "moderate": ("Some pollution", "Sensitive people should take it easy outdoors.", "moderate"),
    "unhealthy_for_sensitive": ("Some pollution", "Children, older people and anyone with asthma should limit long outdoor activity.", "moderate"),
    "poor": ("Polluted air", "Limit long or hard activity outdoors. A mask (N95) helps.", "poor"),
    "unhealthy": ("Polluted air", "Limit long or hard activity outdoors. A mask (N95) helps.", "poor"),
    "very_poor": ("Very polluted air", "Avoid outdoor exercise. Keep windows shut and wear an N95 outside.", "very_poor"),
    "very_unhealthy": ("Very polluted air", "Avoid outdoor exercise. Keep windows shut and wear an N95 outside.", "very_poor"),
    "severe": ("Hazardous air", "Stay indoors with windows shut. Go out only if you must, with an N95.", "severe"),
    "hazardous": ("Hazardous air", "Stay indoors with windows shut. Go out only if you must, with an N95.", "severe"),
}
POLLUTANT_WORDS = {
    "pm25": "fine dust and smoke (PM2.5)",
    "pm10": "dust (PM10)",
    "o3": "ozone, worst on sunny afternoons",
    "no2": "traffic fumes (NO2)",
}


def mild_word(tmax: Optional[float]) -> str:
    """How a day with no heat or cold warning feels, from its high."""
    if tmax is None:
        return "Pleasant"
    if tmax >= WARM_FEELS_C:
        return "Warm"
    if tmax < 20:
        return "Cool"
    return "Pleasant"


def hour_label(h: int) -> str:
    return f"{(h % 12) or 12} {'AM' if h < 12 else 'PM'}"


def _num(x) -> Optional[float]:
    return float(x) if isinstance(x, (int, float)) and math.isfinite(x) else None


def wind_chill(t: Optional[float], wind_kmh: Optional[float]) -> Optional[float]:
    """Wind chill (Environment Canada formula) for t <= 10 C and wind > 4.8 km/h."""
    if t is None:
        return None
    if t > 10 or not wind_kmh or wind_kmh <= 4.8:
        return t
    v = wind_kmh ** 0.16
    return round(13.12 + 0.6215 * t - 11.37 * v + 0.3965 * t * v, 1)


def feels_like(hour: Dict[str, Any]) -> Optional[float]:
    w = hour.get("weather") or {}
    t = _num(w.get("temperature_c"))
    if t is None:
        return None
    if t <= 10:
        return wind_chill(t, _num(w.get("wind_speed_kmh")))
    drivers = ((hour.get("risk") or {}).get("drivers") or {})
    hi = _num(drivers.get("heat_index_c")) or _num(drivers.get("apparent_temperature_c"))
    return round(max(t, hi), 1) if hi is not None and t >= 26 else t


def air_words(aq: Optional[Dict[str, Any]]) -> Optional[Dict[str, Any]]:
    """Plain-language air quality: no numbers needed to understand it."""
    if not aq or aq.get("aqi") is None:
        return None
    cat = aq.get("category") or aq.get("tier")
    word, meaning, key = AIR_WORDS.get(cat, ("Air quality", "", "moderate"))
    main = POLLUTANT_WORDS.get(aq.get("dominant") or "")
    return {
        "label": word,
        "meaning": meaning,
        "level": key,  # good | moderate | poor | very_poor | severe
        "main_pollutant": main,
        "aqi": aq.get("aqi"),
        "scale": "India NAQI" if aq.get("standard") == "naqi" else "US AQI",
    }


def _hour_feel(f: Optional[float]) -> str:
    if f is None:
        return "unknown"
    if f >= VERY_HOT_FEELS_C:
        return "very_hot"
    if f >= HOT_FEELS_C:
        return "hot"
    if f <= VERY_COLD_FEELS_C:
        return "very_cold"
    if f <= COLD_FEELS_C:
        return "cold"
    if f >= WARM_FEELS_C:
        return "warm"
    if f < COOL_FEELS_C:
        return "cool"
    return "comfortable"


FEEL_WORD = {"very_hot": "Very hot", "hot": "Hot", "warm": "Warm", "comfortable": "Pleasant",
             "cool": "Cool",
             "cold": "Cold", "very_cold": "Very cold", "unknown": "—"}


def _hour_tip(feel: str, h: Dict[str, Any], persona: Persona, air: Optional[Dict]) -> str:
    w = h.get("weather") or {}
    rain = _num(w.get("precipitation_probability_percent")) or 0
    uv = _num(w.get("uv_index")) or 0
    day = bool(w.get("is_day", True))
    if feel == "very_hot":
        tip = "Avoid the sun; rest in shade and drink water."
    elif feel == "hot":
        tip = "Shade and water; keep effort light."
    elif feel == "very_cold":
        tip = "Bundle up: layers, cap and gloves."
    elif feel == "cold":
        tip = "Wear a warm layer."
    elif feel == "warm":
        tip = "Warm: drink water and take breaks in shade."
    elif feel == "cool":
        tip = "Cool: a light jacket helps."
    else:
        tip = "Good time to be out."
    if rain >= 60:
        tip += f" Rain likely ({int(rain)}%)."
    elif day and uv >= 8 and feel != "very_hot":
        tip += f" UV {int(round(uv))}: cover up."
    elif air and air["level"] in ("poor", "very_poor", "severe"):
        tip += " Air is polluted."
    return tip


def _today_rows(day: Optional[Dict[str, Any]]) -> List[Dict[str, Any]]:
    rows = []
    for h in (day or {}).get("hourly") or []:
        if not isinstance(h.get("hour"), int):
            continue
        f = feels_like(h)
        w = h.get("weather") or {}
        rows.append({"hour": h["hour"], "h": h, "feels": f,
                     "temp": _num(w.get("temperature_c")),
                     "score": _num((h.get("risk") or {}).get("score"))})
    return rows


def decide_mode(
    hw_day: Dict[str, Any], rows_you: List[Dict[str, Any]], rows_all: List[Dict[str, Any]],
) -> str:
    heat_lv = (hw_day.get("alert") or {}).get("level", "green")
    cold_lv = (hw_day.get("cold_alert") or {}).get("level", "green")
    if LEVEL_RANK.get(cold_lv, 0) > LEVEL_RANK.get(heat_lv, 0):
        return "cold"
    if LEVEL_RANK.get(heat_lv, 0) > 0:
        return "heat"
    feels_you = [r["feels"] for r in rows_you if r["feels"] is not None]
    feels_all = [r["feels"] for r in rows_all if r["feels"] is not None]
    if feels_you and max(feels_you) >= HOT_FEELS_C:
        return "heat"
    if feels_all and (min(feels_all) <= VERY_COLD_FEELS_C
                      or (feels_you and min(feels_you) <= COLD_FEELS_C)):
        return "cold"
    return "mild"


def _steps(mode: str, persona: Persona, *, heat_lv: str, cold_lv: str,
           rows_you: List[Dict], tmin: Optional[float], tmax: Optional[float],
           air: Optional[Dict], uv_max: float, rain_max: float, wind_max: float,
           cc: Optional[str]) -> List[str]:
    steps: List[str] = []
    p = persona.id
    hot_hours = [r["hour"] for r in rows_you if r["feels"] is not None and r["feels"] >= HOT_FEELS_C]
    cold_hours = [r["hour"] for r in rows_you if r["feels"] is not None and r["feels"] <= COLD_FEELS_C]

    if mode == "heat":
        if LEVEL_RANK.get(heat_lv, 0) > 0:
            steps.extend(s.strip().rstrip(".") + "." for s in
                         advice_for(persona, heat_lv, cc).split(". ")
                         if len(s.split()) >= 4 and "emergency" not in s.lower())
        elif hot_hours:
            span = f"{hour_label(min(hot_hours))} to {hour_label(max(hot_hours) + 1)}"
            steps.append(f"It feels {'very ' if any((r['feels'] or 0) >= VERY_HOT_FEELS_C for r in rows_you) else ''}hot from {span}: plan hard tasks outside those hours.")
            steps.append("Drink water before you feel thirsty.")
            if p == "outdoor_worker":
                steps.append("Take 10 minutes in shade every hour.")
            elif p == "older_adult":
                steps.append("Stay in the coolest room in the afternoon.")
            elif p == "student":
                steps.append("Carry water and a cap; play in the morning or evening.")
            elif p == "commuter":
                steps.append("Cover your head on the way and avoid waiting in the sun.")
        if tmin is not None and tmin >= HOT_NIGHT_C:
            steps.append(f"Night stays warm ({tmin:.0f}°): use a fan and open windows once it is cooler outside.")
    elif mode == "cold":
        if LEVEL_RANK.get(cold_lv, 0) > 0:
            steps.extend(COLD_STEPS[cold_lv])
        else:
            if cold_hours:
                steps.append(f"Cold in your {persona.exposure_label} (from {hour_label(min(cold_hours))}): wear layers and cover head and hands.")
            if tmin is not None and tmin <= COLD_NIGHT_C:
                steps.append(f"Night drops to {tmin:.0f}°: keep warm bedding ready.")
        if p == "older_adult":
            steps.append("Older bodies lose heat fast: keep the room warm and eat hot meals.")
        elif p == "outdoor_worker":
            steps.append("Start work after the early-morning cold; keep a dry layer to change into.")
        elif p == "student":
            steps.append("Wear a sweater and socks for the morning trip.")
        elif p == "commuter":
            steps.append("Morning and evening trips are the coldest: cover ears and hands on a two-wheeler.")
        steps.append("Never sleep with a coal or wood heater burning in a closed room.")
    else:
        if tmax is not None:
            word = mild_word(tmax)
            if word == "Warm":
                steps.append(f"Warm afternoon, up to {tmax:.0f}°: keep water with you and take shade breaks.")
            elif word == "Cool":
                steps.append(f"Cool day, up to {tmax:.0f}°: a light jacket for morning and evening.")
            else:
                steps.append(f"Pleasant day, up to {tmax:.0f}°. No heat or cold steps needed.")
        steps.append("Drink water through the day.")

    if uv_max >= 8 and mode != "cold":
        steps.append(f"UV reaches {uv_max:.0f} around midday: sunscreen, cap or umbrella.")
    if rain_max >= 60:
        steps.append(f"Rain likely ({rain_max:.0f}%): carry an umbrella.")
    if wind_max >= 30:
        steps.append(f"Strong wind (up to {wind_max:.0f} km/h): secure loose items.")
    if air and air["level"] in ("poor", "very_poor", "severe"):
        sens = AQ_TIER_RANK.get(persona.aq_min_tier, 3) <= 2
        steps.append(air["meaning"] if not sens else
                     "Polluted air: keep outdoor time short and wear an N95 outside.")
    seen, out = set(), []
    for s in steps:
        if s not in seen:
            seen.add(s)
            out.append(s)
    return out[:6]


def _headline(mode: str, persona: Persona, *, tmax, tmin, rows_you, air, heat_lv, cold_lv,
              rain_max, late: bool = False) -> str:
    you = persona.exposure_label
    if mode == "heat":
        peak = max((r for r in rows_you if r["feels"] is not None), key=lambda r: r["feels"], default=None)
        if LEVEL_RANK.get(heat_lv, 0) > 0:
            first = f"{heat_lv.capitalize()} heatwave day"
        else:
            first = "Hot day"
        peak_txt = f", feels like {peak['feels']:.0f}° around {hour_label(peak['hour'])}" if peak else ""
        return f"{first}{peak_txt}. Plan your {you} around the heat."
    if mode == "cold":
        low = f", down to {tmin:.0f}° at night" if tmin is not None else ""
        first = f"{cold_lv.capitalize()} cold-wave day" if LEVEL_RANK.get(cold_lv, 0) > 0 else "Cold day"
        return f"{first}{low}. Dress warm for your {you}."
    when = f"{mild_word(tmax)} {'evening' if late else 'day'}"
    parts = [f"{when}, {tmin:.0f}° to {tmax:.0f}°" if tmin is not None and tmax is not None
             else when]
    if rain_max >= 60:
        parts.append("rain likely")
    if air and air["level"] in ("poor", "very_poor", "severe"):
        parts.append(air["label"].lower())
    return ", ".join(parts) + "."


WET = ("thunderstorm", "rain", "showers", "drizzle", "snow")


def day_condition(rows: List[Dict[str, Any]]) -> Tuple[Optional[str], Optional[str]]:
    """One weather type for a day: rain/storm if it shows up for 2+ daytime
    hours, otherwise the most common daytime sky."""
    day = [(r["h"].get("weather") or {}) for r in rows if 8 <= r["hour"] <= 18] or \
          [(r["h"].get("weather") or {}) for r in rows]
    conds = [(w.get("condition"), w.get("condition_label")) for w in day if w.get("condition")]
    if not conds:
        return None, None
    for wet in WET:
        hits = [c for c in conds if c[0] == wet]
        if len(hits) >= 2:
            return hits[0]
    counts: Dict[Tuple[str, str], int] = {}
    for c in conds:
        counts[c] = counts.get(c, 0) + 1
    return max(counts, key=lambda c: counts[c])


def _r(x: float) -> int:
    """Round half up, the same way the app rounds."""
    return int(math.floor(float(x) + 0.5))


def heat_explain(hd: Dict[str, Any], dmax: Optional[float]) -> Dict[str, Any]:
    """Why a day is or is not a heatwave, in plain words, plus the numbers."""
    hw = hd.get("heatwave") or {}
    status = hw.get("status") or "unknown"
    normal = _num(hw.get("normal_max_c"))
    dep = _num(hw.get("departure_c"))
    thr = _num(hw.get("threshold_c"))
    if dep is None and dmax is not None and normal is not None:
        dep = round(dmax - normal, 1)
    if status in ("heatwave", "severe_heatwave"):
        word = "Severe heatwave" if status == "severe_heatwave" else "Heatwave"
        if dep is not None and normal is not None:
            text = f"{word}: +{_r(dep)}° above the normal {_r(normal)}° for this place."
        else:
            text = f"{word}: far hotter than usual here."
    elif status == "none":
        if dep is not None and normal is not None:
            ahead = "above" if dep >= 0 else "below"
            text = f"Not a heatwave: {_r(abs(dep))}° {ahead} the normal {_r(normal)}° for this place"
            if thr is not None and dmax is not None and dmax < thr:
                text += f", and under the {_r(thr)}° heatwave line."
            elif dep is not None and dep < 4.5:
                text += "; a heatwave needs about 4.5° or more above normal."
            else:
                text += "."
        else:
            text = "Not a heatwave."
    else:
        text = "Not enough data to judge a heatwave for this day."
    alert = hd.get("alert") or {}
    return {
        "status": status,
        "normal_max_c": normal,
        "departure_c": dep,
        "threshold_c": thr,
        "explain": text,
        "reason": alert.get("reason"),
        "max_heat_index_c": _num(hd.get("max_heat_index_c")),
        "night_heat_index_c": _num(hd.get("min_night_heat_index_c")),
        "peak_hour": hd.get("peak_hour"),
    }


WAKING = (6, 21)  # hours people plan their day around


def _span(a: int, b: int) -> str:
    """a..b inclusive start hours -> '11 AM-4 PM' (end is the hour after b)."""
    return f"{hour_label(a)}–{hour_label((b + 1) % 24)}"


def day_plan(rows: List[Dict[str, Any]], limit: Optional[HeatLimit]) -> Optional[Dict[str, Any]]:
    """Split the waking hours into fine / take care / avoid for this person.

    Returns segments plus a plain sentence such as
    'Fine until 11 AM · Avoid 11 AM–4 PM · Fine after 5 PM'.
    """
    if limit is None:
        return None
    awake = [r for r in rows if WAKING[0] <= r["hour"] < WAKING[1] and r["feels"] is not None]
    feels_all = [r for r in rows if r["feels"] is not None]
    peak = max(feels_all, key=lambda r: r["feels"]) if feels_all else None

    def kind(f: float) -> str:
        return "avoid" if f >= limit.limit_c else "care" if f >= limit.caution_c else "ok"

    segs: List[Dict[str, Any]] = []
    for r in awake:
        k = kind(r["feels"])
        if segs and segs[-1]["kind"] == k and segs[-1]["to"] == r["hour"] - 1:
            segs[-1]["to"] = r["hour"]
            segs[-1]["max_feels_c"] = max(segs[-1]["max_feels_c"], r["feels"])
        else:
            segs.append({"kind": k, "from": r["hour"], "to": r["hour"], "max_feels_c": r["feels"]})
    # A single 'take care' hour next to an 'avoid' stretch only clutters the
    # sentence: fold it into the avoid stretch (the safer side).
    for i, sg in enumerate(segs):
        if sg["kind"] == "care" and sg["from"] == sg["to"] and any(
                0 <= k < len(segs) and segs[k]["kind"] == "avoid" for k in (i - 1, i + 1)):
            sg["kind"] = "avoid"
    merged: List[Dict[str, Any]] = []
    for sg in segs:
        if merged and merged[-1]["kind"] == sg["kind"]:
            merged[-1]["to"] = sg["to"]
            merged[-1]["max_feels_c"] = max(merged[-1]["max_feels_c"], sg["max_feels_c"])
        else:
            merged.append(dict(sg))
    segs = merged
    over = [r for r in feels_all if r["feels"] >= limit.limit_c]

    parts = []
    if not segs:
        text = "No more daytime hours to plan today"
    elif len(segs) == 1:
        text = {"ok": "Fine for you all day",
                "care": "Take care all day: close to your limit",
                "avoid": "Above your limit all day"}[segs[0]["kind"]]
    else:
        for i, sg in enumerate(segs):
            a, b = sg["from"], sg["to"]
            if sg["kind"] == "ok":
                if i == 0:
                    parts.append(f"Fine until {hour_label(b + 1)}")
                elif i == len(segs) - 1:
                    parts.append(f"Fine after {hour_label(a)}")
                else:
                    parts.append(f"Fine {_span(a, b)}")
            elif sg["kind"] == "care":
                parts.append(f"Take care {_span(a, b)}")
            else:
                parts.append(f"Avoid {_span(a, b)}")
        text = " · ".join(parts)
    worst = max((sg["kind"] for sg in segs), key=["ok", "care", "avoid"].index, default="ok")
    return {
        "limit_c": round(limit.limit_c, 1),
        "status": worst,  # ok | care | avoid
        "text": text,
        "segments": [dict(sg, max_feels_c=round(sg["max_feels_c"], 1)) for sg in segs],
        "hours_over": len(over),
        "peak_feels_c": round(peak["feels"], 1) if peak else None,
        "peak_hour": peak["hour"] if peak else None,
        "over_by_c": round(peak["feels"] - limit.limit_c, 1) if peak else None,
    }


def build(
    *, persona: Persona, heatwave: Dict[str, Any], forecast: Dict[str, Any],
    today: Optional[str], country_code: Optional[str], alerts: List[Dict[str, Any]],
    limit: Optional[HeatLimit] = None,
    limit_for_day=None,
) -> Dict[str, Any]:
    """limit: today's personal heat limit. limit_for_day(i, day_high) gives
    the limit for day i (it rises as a newcomer adjusts); defaults to limit."""
    hw_days = heatwave.get("daily") or []
    fc_days = forecast.get("days") or []
    if today is None and fc_days:
        today = fc_days[0].get("date")
    hw_by = {d.get("date"): d for d in hw_days}
    fc_today = next((d for d in fc_days if d.get("date") == today), fc_days[0] if fc_days else None)
    hw_today = hw_by.get(today) or (hw_days[0] if hw_days else {})

    rows_all = _today_rows(fc_today)
    rows_you = [r for r in rows_all if persona.in_exposure(r["hour"])]
    daily = (fc_today or {}).get("daily") or {}
    tmax = _num(daily.get("max_temperature_c"))
    tmin = _num(daily.get("min_temperature_c"))
    air = air_words(daily.get("air_quality"))
    weather = [r["h"].get("weather") or {} for r in rows_all]
    uv_max = max((_num(w.get("uv_index")) or 0 for w in weather), default=0)
    rain_max = max((_num(w.get("precipitation_probability_percent")) or 0 for w in weather), default=0)
    wind_max = max((_num(w.get("wind_speed_kmh")) or 0 for w in weather), default=0)
    heat_lv = (hw_today.get("alert") or {}).get("level", "green")
    cold_lv = (hw_today.get("cold_alert") or {}).get("level", "green")
    if heat_lv not in LEVEL_RANK:
        heat_lv = "green"
    if cold_lv not in LEVEL_RANK:
        cold_lv = "green"

    mode = decide_mode(hw_today, rows_you, rows_all)
    level = {"heat": heat_lv, "cold": cold_lv}.get(mode, "green")
    steps = _steps(mode, persona, heat_lv=heat_lv, cold_lv=cold_lv, rows_you=rows_you,
                   tmin=tmin, tmax=tmax, air=air, uv_max=uv_max, rain_max=rain_max,
                   wind_max=wind_max, cc=country_code)
    headline = _headline(mode, persona, tmax=tmax, tmin=tmin, rows_you=rows_you, air=air,
                         heat_lv=heat_lv, cold_lv=cold_lv, rain_max=rain_max,
                         late=bool(rows_all) and rows_all[0]["hour"] >= 17)

    you = day_plan(rows_all, limit)
    if you and you["status"] == "avoid":
        avoid = [sg for sg in you["segments"] if sg["kind"] == "avoid"]
        spans = " and ".join(_span(sg["from"], sg["to"]) for sg in avoid)
        steps.insert(0, f"Stay out of the heat {spans}: it feels hotter than your limit of "
                        f"{limit.limit_c:.0f}°.")
        headline = f"Above your {limit.limit_c:.0f}° limit {spans}. {you['text'].split(' · ')[0]}."
        if mode == "mild":
            mode, level = "heat", "yellow"
    elif you and you["status"] == "care" and mode != "cold":
        care = [sg for sg in you["segments"] if sg["kind"] == "care"]
        spans = " and ".join(_span(sg["from"], sg["to"]) for sg in care)
        steps.insert(0, f"Close to your limit {spans}: take breaks in shade and drink water.")

    # Personal cold limit: the hours it feels colder than this person handles.
    cold_lim = getattr(limit, "cold", None) if limit else None
    if cold_lim is not None and cold_lim.asked:
        wake = [r for r in rows_all if 6 <= r["hour"] < 23 and r["feels"] is not None]
        below = [r for r in wake if r["feels"] < cold_lim.limit_c]
        if below:
            lo = min(below, key=lambda r: r["feels"])
            very = lo["feels"] < cold_lim.avoid_c
            first, last = min(r["hour"] for r in below), max(r["hour"] for r in below)
            span = "all day" if first <= 6 and last >= 22 else _span(first, last)
            steps.insert(0, (f"Very cold for you {span} (down to {lo['feels']:.0f}°, your cold limit "
                             f"is {cold_lim.limit_c:.0f}°): keep trips short and wear warm layers."
                             if very else
                             f"Colder than your {cold_lim.limit_c:.0f}° cold limit {span}: "
                             "wear layers and cover head and hands."))
            if mode != "heat":
                headline = (f"Below your {cold_lim.limit_c:.0f}° cold limit {span}, "
                            f"down to {lo['feels']:.0f}°.")
                if mode == "mild":
                    mode, level = "cold", "yellow" if very else "green"

    # Best hours to be out: most comfortable feels-like between 6 AM and 9 PM.
    def comfort(r):
        return abs((r["feels"] if r["feels"] is not None else 99) - 24)
    candidates = [r for r in rows_all if 6 <= r["hour"] < 21 and r["feels"] is not None]
    best = sorted(sorted(candidates, key=comfort)[:3], key=lambda r: r["hour"])

    hours = []
    for r in rows_all:
        h = r["h"]
        w = h.get("weather") or {}
        hair = air_words(h.get("air_quality"))
        feel = _hour_feel(r["feels"])
        hours.append({
            "hour": r["hour"],
            "label": hour_label(r["hour"]),
            "yours": persona.in_exposure(r["hour"]),
            "temperature_c": r["temp"],
            "feels_like_c": r["feels"],
            "feel": feel,
            "feel_label": FEEL_WORD[feel],
            "condition": w.get("condition"),
            "condition_label": w.get("condition_label"),
            "is_day": w.get("is_day"),
            "rain_percent": _num(w.get("precipitation_probability_percent")),
            "uv_index": _num(w.get("uv_index")),
            "air": hair,
            "heat_stress": heat_stress_tier(r["score"]) if r["score"] is not None else None,
            "tip": _hour_tip(feel, h, persona, hair),
            "for_you": (None if limit is None or r["feels"] is None else
                        "avoid" if r["feels"] >= limit.limit_c else
                        "care" if r["feels"] >= limit.caution_c else "ok"),
        })

    days = []
    for d in fc_days[:10]:
        dd = d.get("daily") or {}
        hd = hw_by.get(d.get("date")) or {}
        hl = (hd.get("alert") or {}).get("level", "green")
        cl = (hd.get("cold_alert") or {}).get("level", "green")
        d_rows = _today_rows(d)
        d_you = [r for r in d_rows if persona.in_exposure(r["hour"])]
        d_mode = decide_mode(hd, d_you, d_rows) if d_rows else (
            "heat" if LEVEL_RANK.get(hl, 0) else "cold" if LEVEL_RANK.get(cl, 0) else "mild")
        dmax, dmin = _num(dd.get("max_temperature_c")), _num(dd.get("min_temperature_c"))
        # Today's forecast only covers the hours left; the heatwave analysis
        # has the whole day.
        hmax, hmin = _num(hd.get("max_temperature_c")), _num(hd.get("min_temperature_c"))
        if hmax is not None and (dmax is None or hmax > dmax):
            dmax = hmax
        if hmin is not None and (dmin is None or hmin < dmin):
            dmin = hmin
        dair = air_words(dd.get("air_quality"))
        cond, cond_label = day_condition(d_rows)
        d_rain = [_num((r["h"].get("weather") or {}).get("precipitation_probability_percent"))
                  for r in d_rows]
        d_rain = [x for x in d_rain if x is not None]
        if d_mode == "heat":
            line = (f"{hl.capitalize()} heatwave" if LEVEL_RANK.get(hl, 0) else "Hot") + \
                   (f", high {dmax:.0f}°" if dmax is not None else "")
        elif d_mode == "cold":
            line = (f"{cl.capitalize()} cold wave" if LEVEL_RANK.get(cl, 0) else "Cold") + \
                   (f", low {dmin:.0f}°" if dmin is not None else "")
        else:
            line = mild_word(dmax)
        if dair and dair["level"] in ("poor", "very_poor", "severe"):
            line += f"; {dair['label'].lower()}"
        days.append({
            "date": d.get("date"),
            "mode": d_mode,
            "heat_level": hl if hl in LEVEL_RANK else "green",
            "cold_level": cl if cl in LEVEL_RANK else "green",
            "max_c": dmax,
            "min_c": dmin,
            "air": dair,
            "condition": cond,
            "condition_label": cond_label,
            "rain_max_percent": max(d_rain) if d_rain else None,
            "heat": heat_explain(hd, dmax),
            "humidity_avg": _num(dd.get("avg_humidity_percent")),
            "line": line,
            "you": (d_plan := day_plan(
                d_rows, limit_for_day(len(days), dmax) if limit_for_day else limit)),
            "for_you": bool(d_plan and d_plan["hours_over"]) or (LEVEL_RANK.get(hl, 0) >= LEVEL_RANK.get(persona.heatwave_min_level, 2)
                        or LEVEL_RANK.get(cl, 0) >= LEVEL_RANK.get(persona.heatwave_min_level, 2)),
        })

    now_row = None
    return {
        "persona": {"id": persona.id, "label": persona.label,
                    "exposure_label": persona.exposure_label,
                    "exposure_hours": [list(w) for w in persona.exposure_hours]},
        "date": today,
        "mode": mode,  # heat | cold | mild
        "level": level,
        "headline": headline,
        "headline_source": "rules",
        "you": you,
        "heat_limit": limit.to_dict() if limit else None,
        "cold_limit": limit.cold.to_dict() if limit is not None and limit.cold else None,
        "steps": steps,
        "emergency": (f"Dizziness, confusion, fainting or very cold, numb skin is an emergency: "
                      f"call {emergency_number(country_code)}.")
        if mode != "mild" else None,
        "today": {"max_c": tmax, "min_c": tmin, "uv_max": uv_max or None,
                  "rain_max_percent": rain_max or None, "air": air},
        "best_hours": [{"hour": r["hour"], "label": hour_label(r["hour"]),
                        "feels_like_c": r["feels"]} for r in best],
        "hours": hours,
        "days": days,
        "alerts": alerts,
        "now": now_row,
    }
