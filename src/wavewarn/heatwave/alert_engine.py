"""
Alert engine: turns a heatwave assessment and an hourly forecast into the
alerts one person should get, based on their persona.

It is stateless. Every alert has a stable id built from the place, the date
and the level, so the app can remember which ids it has already shown and
only notify about new or escalated ones (a heatwave going from orange to red
gets a new id; the same orange heatwave seen again does not).

Alert kinds, most important first:
  official     - an official (CAP) heat warning for this place
  heatwave     - IMD-style heatwave at or above the persona's colour
  cold_wave    - IMD-style cold wave at or above the persona's colour
  heat_stress  - heat stress during the persona's exposure hours
  warm_night   - nights that stay hot (personas with warm_nights)
  air_quality  - air quality at or above the persona's tier
  storm        - thunderstorms (lightning) today or tomorrow
  heavy_rain   - heavy rain today or tomorrow (roads may flood)

Every alert also carries `actions`: the fixed steps for its kind and colour
(heatwave/actions.py), so a colour always means the same thing to do.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any, Dict, List, Optional

from .actions import actions_for, level_name
from .personas import (
    AQ_TIER_RANK,
    LEVEL_RANK,
    Persona,
    advice_for,
    heat_stress_tier,
)

LEVEL_LABEL = {"yellow": "Yellow", "orange": "Orange", "red": "Red"}
KIND_ORDER = {"official": 0, "heatwave": 1, "cold_wave": 2, "personal_heat": 3, "heat_stress": 3,
              "personal_cold": 3, "warm_night": 4, "storm": 4, "snow": 4, "heavy_rain": 5, "wind": 5,
              "air_quality": 5}
OFFICIAL_SEVERITY_LEVEL = {"Extreme": "red", "Severe": "orange", "Moderate": "yellow"}
# Heat stress and air quality only look at today and tomorrow: further out
# the hourly detail is too uncertain to act on.
SHORT_HORIZON_DAYS = 2


@dataclass
class Alert:
    id: str
    kind: str
    level: str  # yellow / orange / red
    date: Optional[str]
    title: str
    body: str
    priority: str  # "high" (may notify at night) or "normal"
    actions: List[str] = field(default_factory=list)

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        d["level_name"] = level_name(self.level)["name"]
        d["level_meaning"] = level_name(self.level)["meaning"]
        return d


def _hour_label(h: int) -> str:
    suffix = "AM" if h < 12 else "PM"
    return f"{(h % 12) or 12} {suffix}"


def _day_label(date: str, today: Optional[str]) -> str:
    if today and date == today:
        return "today"
    return f"on {date}"


def _place_key(lat: float, lon: float) -> str:
    return f"{lat:.2f},{lon:.2f}"


def _official_alerts(heatwave: Dict[str, Any], key: str) -> List[Alert]:
    out = []
    for a in (heatwave.get("official_warning") or {}).get("alerts") or []:
        ident = a.get("identifier") or a.get("source_url") or a.get("headline")
        if not ident:
            continue
        level = OFFICIAL_SEVERITY_LEVEL.get(a.get("severity") or "", "orange")
        title = a.get("event") or "Official heat warning"
        body = a.get("headline") or a.get("description") or title
        if a.get("instruction"):
            body = f"{body} {a['instruction']}"
        out.append(Alert(f"{key}|official|{ident}", "official", level, None,
                         f"Official warning: {title}", body[:400], "high"))
    return out


def _heatwave_alert(
    daily: List[Dict[str, Any]], persona: Persona, key: str,
    today: Optional[str], country: Optional[str],
) -> Optional[Alert]:
    need = LEVEL_RANK.get(persona.heatwave_min_level, 2)
    hits = [d for d in daily
            if LEVEL_RANK.get((d.get("alert") or {}).get("level", "green"), 0) >= need]
    if not hits:
        return None
    first = hits[0]
    worst = max(hits, key=lambda d: LEVEL_RANK[d["alert"]["level"]])
    level = worst["alert"]["level"]
    reason = worst["alert"].get("reason") or ""
    peak_t = worst.get("max_temperature_c")
    when = _day_label(first["date"], today)
    title = f"{LEVEL_LABEL[level]} heatwave alert {when}"
    temp = f" Highs up to {peak_t:.0f}°C." if isinstance(peak_t, (int, float)) else ""
    body = f"{reason}{temp} {advice_for(persona, level, country)}".strip()
    return Alert(f"{key}|heatwave|{first['date']}|{level}", "heatwave", level,
                 first["date"], title, body, "high" if level == "red" else "normal")


def _cold_wave_alert(
    daily: List[Dict[str, Any]], persona: Persona, key: str, today: Optional[str],
) -> Optional[Alert]:
    from .imd_coldwave import COLD_ADVICE
    need = LEVEL_RANK.get(persona.heatwave_min_level, 2)
    hits = [d for d in daily
            if LEVEL_RANK.get((d.get("cold_alert") or {}).get("level", "green"), 0) >= need]
    if not hits:
        return None
    first = hits[0]
    # Worst colour first, then the coldest night among those days.
    worst = max(hits, key=lambda d: (LEVEL_RANK[d["cold_alert"]["level"]],
                                     -(d.get("min_temperature_c") if isinstance(
                                         d.get("min_temperature_c"), (int, float)) else 99.0)))
    level = worst["cold_alert"]["level"]
    low = worst.get("min_temperature_c")
    temp = f" Lows down to {low:.0f}°C." if isinstance(low, (int, float)) else ""
    body = f"{worst['cold_alert'].get('reason') or ''}{temp} {COLD_ADVICE[level]}".strip()
    title = f"{LEVEL_LABEL[level]} cold-wave alert {_day_label(first['date'], today)}"
    return Alert(f"{key}|cold_wave|{first['date']}|{level}", "cold_wave", level,
                 first["date"], title, body, "high" if level == "red" else "normal")


def _heat_stress_alerts(
    days: List[Dict[str, Any]], persona: Persona, key: str,
    today: Optional[str], covered_dates: set, country: Optional[str],
) -> List[Alert]:
    out = []
    for day in days[:SHORT_HORIZON_DAYS]:
        date = day.get("date")
        if date in covered_dates:
            continue  # the heatwave alert already covers this day
        hours = [
            (h.get("hour"), (h.get("risk") or {}).get("score"))
            for h in day.get("hourly") or []
            if isinstance(h.get("hour"), int) and persona.in_exposure(h["hour"])
        ]
        hours = [(hr, s) for hr, s in hours if isinstance(s, (int, float))]
        if not hours:
            continue
        peak_hour, peak = max(hours, key=lambda x: x[1])
        if peak < persona.heat_stress_min_score:
            continue
        tier = heat_stress_tier(peak)
        level = "red" if tier == "extreme" else "orange"
        above = [hr for hr, s in hours if s >= persona.heat_stress_min_score]
        span = f"{_hour_label(min(above))} to {_hour_label(max(above) + 1)}"
        title = f"{tier.capitalize()} heat stress {_day_label(date, today)}"
        body = (f"Heat stress peaks around {_hour_label(peak_hour)} "
                f"({span}) during your {persona.exposure_label}. "
                f"{advice_for(persona, level, country)}")
        out.append(Alert(f"{key}|heat_stress|{date}|{tier}", "heat_stress", level,
                         date, title, body, "normal"))
    return out


def _personal_alerts(
    days: List[Dict[str, Any]], limit_c: float, persona: Persona, key: str,
    today: Optional[str], country: Optional[str],
) -> List[Alert]:
    """Today and tomorrow: hours when it feels hotter than this person's own limit."""
    from .briefing import feels_like  # local import: briefing does not import us

    out = []
    for day in days[:SHORT_HORIZON_DAYS]:
        date = day.get("date")
        hours = [(h["hour"], feels_like(h)) for h in day.get("hourly") or []
                 if isinstance(h.get("hour"), int) and 6 <= h["hour"] < 21]
        over = [(hr, f) for hr, f in hours if f is not None and f >= limit_c]
        if not over:
            continue
        peak_hour, peak = max(over, key=lambda x: x[1])
        by = peak - limit_c
        level = "red" if by >= 5 else "orange" if by >= 2 else "yellow"
        span = f"{_hour_label(min(hr for hr, _ in over))} to {_hour_label(max(hr for hr, _ in over) + 1)}"
        title = f"Above your heat limit {_day_label(date, today)}"
        body = (f"It will feel like up to {peak:.0f}° around {_hour_label(peak_hour)}; "
                f"your limit is {limit_c:.0f}°. Avoid being out {span}. "
                f"{advice_for(persona, level, country)}")
        out.append(Alert(f"{key}|personal|{date}|{round(limit_c)}|{level}", "personal_heat",
                         level, date, title, body, "normal"))
    return out


def _personal_cold_alerts(
    days: List[Dict[str, Any]], limit_c: float, key: str, today: Optional[str],
) -> List[Alert]:
    """Today and tomorrow, 6 AM to 11 PM: hours colder than this person's own cold limit."""
    from .briefing import feels_like
    from .heat_profile import COLD_AVOID_BAND_C

    out = []
    for day in days[:SHORT_HORIZON_DAYS]:
        date = day.get("date")
        hours = [(h["hour"], feels_like(h)) for h in day.get("hourly") or []
                 if isinstance(h.get("hour"), int) and 6 <= h["hour"] < 23]
        under = [(hr, f) for hr, f in hours if f is not None and f < limit_c]
        if not under:
            continue
        low_hour, low = min(under, key=lambda x: x[1])
        by = limit_c - low
        level = "red" if by >= COLD_AVOID_BAND_C + 4 else "orange" if by >= COLD_AVOID_BAND_C else "yellow"
        span = f"{_hour_label(min(hr for hr, _ in under))} to {_hour_label(max(hr for hr, _ in under) + 1)}"
        out.append(Alert(
            f"{key}|personal_cold|{date}|{round(limit_c)}|{level}", "personal_cold", level, date,
            f"Colder than you handle well {_day_label(date, today)}",
            f"It will feel like {low:.0f}° around {_hour_label(low_hour)}; your cold limit is "
            f"{limit_c:.0f}°. Cold from {span}: wear layers, cover head and hands, keep trips short.",
            "normal"))
    return out


def _warm_night_alerts(
    heatwave: Dict[str, Any], persona: Persona, key: str,
    horizon_dates: List[str], today: Optional[str],
) -> List[Alert]:
    if not persona.warm_nights:
        return []
    nights = [n for n in (heatwave.get("heatwave") or {}).get("warm_nights") or []
              if n.get("date") in horizon_dates]
    if not nights:
        return []
    first = nights[0]
    very = any(n.get("type") == "very_warm_night" for n in nights)
    level = "orange" if very else "yellow"
    title = f"Hot nights ahead, starting {_day_label(first['date'], today).replace('on ', '')}"
    body = ("Nights will stay much warmer than normal, so the body cannot cool down. "
            "Open windows after dark if it is cooler outside, use a fan and wet cloths, "
            "and drink water before bed.")
    return [Alert(f"{key}|warm_night|{first['date']}|{level}", "warm_night", level,
                  first["date"], title, body, "normal")]


def _air_quality_alerts(
    days: List[Dict[str, Any]], persona: Persona, key: str, today: Optional[str],
) -> List[Alert]:
    need = AQ_TIER_RANK.get(persona.aq_min_tier, 3)
    for day in days[:SHORT_HORIZON_DAYS]:
        aq = (day.get("daily") or {}).get("air_quality") or {}
        tier = aq.get("tier")
        if tier is None or AQ_TIER_RANK.get(tier, -1) < need:
            continue
        category = (aq.get("category") or tier).replace("_", " ")
        level = "red" if AQ_TIER_RANK[tier] >= 4 else "orange" if AQ_TIER_RANK[tier] >= 3 else "yellow"
        date = day.get("date")
        title = f"Air quality {category} {_day_label(date, today)}"
        body = (f"AQI about {aq.get('aqi')} ({aq.get('standard_name') or 'AQI'}). "
                "Limit long or hard activity outdoors and keep windows closed when the air is worst.")
        return [Alert(f"{key}|air_quality|{date}|{tier}", "air_quality", level,
                      date, title, body, "normal")]
    return []


# Weather codes (WMO): thunderstorm, with hail; heavy rain and violent showers.
STORM_CODES = {95: "orange", 96: "red", 99: "red"}
HEAVY_RAIN_CODES = {65: "orange", 82: "orange", 63: "yellow", 81: "yellow"}
# Snow and freezing rain: icy roads. Freezing rain is the worst for travel.
SNOW_CODES = {71: "yellow", 73: "yellow", 77: "yellow", 85: "yellow", 75: "orange", 86: "orange",
              56: "orange", 57: "orange", 66: "orange", 67: "red"}
WIND_LEVELS = [(75, "red"), (60, "orange"), (50, "yellow")]  # sustained km/h


def _rain_alerts(
    days: List[Dict[str, Any]], key: str, today: Optional[str],
) -> List[Alert]:
    """Thunderstorms and heavy rain today and tomorrow, 6 AM to midnight.

    A storm needs one stormy hour; heavy rain needs two or more hours of
    heavy-rain codes with a high chance, so a passing shower does not alert."""
    out: List[Alert] = []
    for day in days[:SHORT_HORIZON_DAYS]:
        date = day.get("date")
        storm_hours, rain_hours, snow_hours, wind_hours = [], [], [], []
        storm_level = rain_level = snow_level = wind_level = None
        ice = False
        top_wind = 0.0

        def up(cur, lv):
            return lv if LEVEL_RANK.get(lv, 0) > LEVEL_RANK.get(cur or "", 0) else cur

        for h in day.get("hourly") or []:
            hr = h.get("hour")
            if not isinstance(hr, int) or hr < 6:
                continue
            w = h.get("weather") or {}
            code = w.get("weather_code")
            prob = w.get("precipitation_probability_percent")
            prob = prob if isinstance(prob, (int, float)) else None
            wind = w.get("wind_speed_kmh")
            if isinstance(wind, (int, float)):
                for top, lv in WIND_LEVELS:
                    if wind >= top:
                        wind_hours.append(hr)
                        wind_level = up(wind_level, lv)
                        top_wind = max(top_wind, wind)
                        break
            if code in STORM_CODES:
                storm_hours.append(hr)
                storm_level = up(storm_level, STORM_CODES[code])
            elif code in SNOW_CODES and (prob is None or prob >= 50):
                snow_hours.append(hr)
                snow_level = up(snow_level, SNOW_CODES[code])
                ice = ice or code in (56, 57, 66, 67)
            elif code in HEAVY_RAIN_CODES and (prob is None or prob >= 60):
                rain_hours.append(hr)
                rain_level = up(rain_level, HEAVY_RAIN_CODES[code])
        when = _day_label(date, today)
        if storm_hours:
            span = f"{_hour_label(min(storm_hours))} to {_hour_label(max(storm_hours) + 1)}"
            out.append(Alert(
                f"{key}|storm|{date}|{storm_level}", "storm", storm_level, date,
                f"Thunderstorms {when}",
                f"Lightning and strong gusts likely between {span}. "
                "Plan travel around it and get indoors when you hear thunder.",
                "high" if storm_level == "red" else "normal"))
        if len(rain_hours) >= 2:
            # Four or more hours of heavy rain: roads and underpasses can flood.
            if len(rain_hours) >= 4 and rain_level == "orange":
                rain_level = "red" if len(rain_hours) >= 6 else "orange"
            span = f"{_hour_label(min(rain_hours))} to {_hour_label(max(rain_hours) + 1)}"
            flood = " Low roads and underpasses may flood." if rain_level != "yellow" else ""
            out.append(Alert(
                f"{key}|heavy_rain|{date}|{rain_level}", "heavy_rain", rain_level, date,
                f"Heavy rain {when}",
                f"Heavy rain likely between {span}.{flood} Allow extra travel time.",
                "normal"))
        if len(snow_hours) >= 2:
            if len(snow_hours) >= 6 and snow_level == "yellow":
                snow_level = "orange"
            span = f"{_hour_label(min(snow_hours))} to {_hour_label(max(snow_hours) + 1)}"
            what = "Freezing rain" if ice else "Snow"
            out.append(Alert(
                f"{key}|snow|{date}|{snow_level}", "snow", snow_level, date,
                f"{what} {when}",
                f"{what} likely between {span}. Roads and paths can turn icy. "
                "Travel only if you must, slowly, and keep warm.",
                "high" if snow_level == "red" else "normal"))
        if len(wind_hours) >= 2:
            span = f"{_hour_label(min(wind_hours))} to {_hour_label(max(wind_hours) + 1)}"
            out.append(Alert(
                f"{key}|wind|{date}|{wind_level}", "wind", wind_level, date,
                f"Strong winds {when}",
                f"Winds up to {top_wind:.0f} km/h between {span}. Watch for falling branches "
                "and signboards; two-wheelers, take extra care.",
                "high" if wind_level == "red" else "normal"))
    return out


def _today_advice(
    daily: List[Dict[str, Any]], days: List[Dict[str, Any]],
    persona: Persona, today: Optional[str], country: Optional[str],
) -> Dict[str, Any]:
    day0 = next((d for d in daily if d.get("date") == today), daily[0] if daily else {})
    level = (day0.get("alert") or {}).get("level", "green")
    if level not in LEVEL_RANK:
        level = "green"
    best_hours: List[int] = []
    f0 = next((d for d in days if d.get("date") == day0.get("date")), None)
    if f0:
        scored = [(h["hour"], h["risk"]["score"]) for h in f0.get("hourly") or []
                  if isinstance((h.get("risk") or {}).get("score"), (int, float))
                  and 6 <= h.get("hour", -1) < 21]
        best_hours = [hr for hr, _ in sorted(scored, key=lambda x: x[1])[:3]]
    return {
        "date": day0.get("date"),
        "level": level,
        "text": advice_for(persona, level, country),
        "coolest_daytime_hours": sorted(best_hours),
    }


def _outlook(
    all_daily: List[Dict[str, Any]], persona: Persona, today: Optional[str], days: int = 5,
) -> List[Dict[str, Any]]:
    """Heatwave colour for the next few days, and whether it is at or above
    the colour this persona is alerted at."""
    need = LEVEL_RANK.get(persona.heatwave_min_level, 2)
    out = []
    for d in [x for x in all_daily if not today or x.get("date", "") >= today][:days]:
        level = (d.get("alert") or {}).get("level", "green")
        if level not in LEVEL_RANK:
            level = "green"
        tmax = d.get("max_temperature_c")
        out.append({
            "date": d.get("date"),
            "level": level,
            "for_you": LEVEL_RANK[level] >= need and level != "green",
            "max_temperature_c": round(float(tmax), 1) if isinstance(tmax, (int, float)) else None,
        })
    return out


def _exposure(
    days: List[Dict[str, Any]], persona: Persona, date: Optional[str],
) -> Dict[str, Any]:
    """Today's heat stress in this persona's exposure hours, hour by hour.
    `above_limit` marks hours at or above the persona's heat-stress alert score."""
    f0 = next((d for d in days if d.get("date") == date), days[0] if days else None)
    hours = []
    for h in (f0 or {}).get("hourly") or []:
        hr, score = h.get("hour"), (h.get("risk") or {}).get("score")
        if not isinstance(hr, int) or not isinstance(score, (int, float)):
            continue
        if not persona.in_exposure(hr):
            continue
        hours.append({
            "hour": hr,
            "score": int(round(score)),
            "tier": heat_stress_tier(score),
            "above_limit": score >= persona.heat_stress_min_score,
        })
    return {
        "label": persona.exposure_label,
        "windows": [list(w) for w in persona.exposure_hours],
        "limit_score": persona.heat_stress_min_score,
        "hours": hours,
    }


def evaluate(
    *,
    persona: Persona,
    heatwave: Dict[str, Any],
    forecast: Dict[str, Any],
    latitude: float,
    longitude: float,
    horizon_days: int = 3,
    today: Optional[str] = None,
    country_code: Optional[str] = None,
    heat_limit_c: Optional[float] = None,
    cold_limit_c: Optional[float] = None,
) -> Dict[str, Any]:
    key = _place_key(latitude, longitude)
    all_daily = heatwave.get("daily") or []
    if today is None and all_daily:
        today = all_daily[0].get("date")
    daily = [d for d in all_daily if not today or d.get("date", "") >= today][:horizon_days]
    days = [d for d in forecast.get("days") or [] if not today or d.get("date", "") >= today]
    horizon_dates = [d.get("date") for d in daily]

    alerts: List[Alert] = []
    alerts += _official_alerts(heatwave, key)
    hw = _heatwave_alert(daily, persona, key, today, country_code)
    covered = set()
    if hw:
        alerts.append(hw)
        need = LEVEL_RANK.get(persona.heatwave_min_level, 2)
        covered = {d["date"] for d in daily
                   if LEVEL_RANK.get((d.get("alert") or {}).get("level", "green"), 0) >= need}
    cw = _cold_wave_alert(daily, persona, key, today)
    if cw:
        alerts.append(cw)
    if heat_limit_c is not None:
        mine = _personal_alerts(days, heat_limit_c, persona, key, today, country_code)
        mine = [a for a in mine if a.date not in covered]
        alerts += mine
        covered = covered | {a.date for a in mine}
    if cold_limit_c is not None:
        cold_dates = {a.date for a in alerts if a.kind == "cold_wave"}
        alerts += [a for a in _personal_cold_alerts(days, cold_limit_c, key, today)
                   if a.date not in cold_dates]
    alerts += _heat_stress_alerts(days, persona, key, today, covered, country_code)
    alerts += _warm_night_alerts(heatwave, persona, key, horizon_dates, today)
    alerts += _air_quality_alerts(days, persona, key, today)
    alerts += _rain_alerts(days, key, today)
    for a in alerts:
        if not a.actions:
            a.actions = actions_for(a.kind, a.level, country_code)

    alerts.sort(key=lambda a: (KIND_ORDER[a.kind], -LEVEL_RANK.get(a.level, 0)))
    today_advice = _today_advice(daily, days, persona, today, country_code)
    return {
        "persona": persona.id,
        "today": today_advice,
        "alerts": [a.to_dict() for a in alerts],
        "outlook": _outlook(all_daily, persona, today),
        "exposure": _exposure(days, persona, today_advice.get("date")),
    }
