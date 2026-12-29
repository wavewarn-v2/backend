"""
Safe hours: when is it safe for THIS person to work, travel or be out?

Used by GET /me/safe-hours (the app's "Safe hours" screen) and by the
morning push ("Today's safe hours").

Every waking hour (5 AM to 10 PM) gets one plain verdict for the chosen
activity:
  ok    - safe
  care  - fine with care (water, shade, breaks)
  avoid - stay out of it if you possibly can
and one or more plain reasons ("feels 41°, above your 37° limit",
"very polluted air", "strong sun", "storm likely").

How an hour is judged:
- Heat: the hour's feels-like against the person's own heat limit
  (heat_profile.compute_limit): at or above the limit -> avoid; within
  3° below it -> care.
- Outdoor work: the WBGT estimate decides a work-rest pattern for moderate
  work (after the ACGIH / NIOSH tables, rounded): under 27.5 work normally,
  then 45/15, 30/30, 15/45 minutes of work/rest per hour, and stop heavy
  work at 32. The thresholds move down for people more sensitive to heat
  (half a degree per degree their limit is below 39, at most 3).
- Travel: by car with AC the heat matters less (one level softer); on foot
  or two-wheeler the sun matters more.
- Exercise: air matters more (polluted air makes a safe hour 'care').
- Cold: feels-like under 10° is 'care', under 3° 'avoid' (2° stricter for
  children and older people), for places and seasons where cold is the risk.
- Air: very polluted or hazardous air turns safe hours into 'care' for
  everyone outdoors; for exercise and outdoor work, polluted air already does.
- Rain and storms are noted, never block an hour on their own, except
  thunderstorms, which make an hour 'care'.

From the hours it builds windows ("Safe 5-10 AM · Avoid 12-5 PM"), the best
start time for a task of the chosen length (and the next best, and the time
to avoid), a work-rest plan for outdoor work, and tips for the activity.
General guidance, not medical advice.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Sequence

from .briefing import _num, _today_rows, air_words, hour_label
from .heat_profile import HeatLimit

AWAKE = (5, 22)  # 5 AM to 10 PM: the hours people plan around
RANK = {"ok": 0, "care": 1, "avoid": 2}

ACTIVITIES = {
    "general": "Being outside",
    "travel": "Travel",
    "work": "Work outside",
    "exercise": "Exercise",
    "errands": "Errands",
}
TRAVEL_MODES = {
    "walk": "On foot",
    "two_wheeler": "Two-wheeler or cycle",
    "bus": "Bus, train or auto",
    "car_ac": "Car with AC",
}

# Moderate work, acclimatised worker: (WBGT below, work-rest pattern).
WORK_REST = [
    (27.5, "normal"),
    (29.0, "45/15"),
    (30.5, "30/30"),
    (32.0, "15/45"),
]
WORK_TEXT = {
    "normal": "Work normally. Drink a cup of water every 20 minutes",
    "45/15": "Work 45 minutes, rest 15 in the shade, every hour",
    "30/30": "Work 30 minutes, rest 30 in the shade, every hour",
    "15/45": "Only light work: 15 minutes on, 45 minutes rest",
    "stop": "Stop heavy work outside. Move it earlier or later",
}
WORK_KIND = {"normal": "ok", "45/15": "care", "30/30": "care", "15/45": "avoid", "stop": "avoid"}

COLD_CARE_C, COLD_AVOID_C = 10.0, 3.0
POOR_AIR = {"poor", "very_poor", "severe"}
BAD_AIR = {"very_poor", "severe"}
STORM_CODES = {95, 96, 99}


@dataclass
class Hour:
    hour: int
    kind: str
    feels: Optional[float]
    reasons: List[str]
    work: Optional[str] = None
    uv: Optional[float] = None
    rain: Optional[float] = None
    air: Optional[str] = None
    condition_label: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "hour": self.hour,
            "label": hour_label(self.hour),
            "kind": self.kind,
            "feels_like_c": self.feels,
            "reasons": self.reasons,
            "work": self.work,
            "work_text": WORK_TEXT.get(self.work) if self.work else None,
            "uv_index": self.uv,
            "rain_percent": self.rain,
            "air": self.air,
            "condition_label": self.condition_label,
        }


def work_rest(wbgt: Optional[float], shift: float) -> Optional[str]:
    if wbgt is None:
        return None
    for top, pattern in WORK_REST:
        if wbgt < top + shift:
            return pattern
    return "stop"


def work_shift(limit: Optional[HeatLimit]) -> float:
    """Sensitive people reach each work-rest step at a lower WBGT."""
    if limit is None:
        return 0.0
    return max(-3.0, min(0.0, (limit.limit_c - limit.base_c) * 0.5))


def judge_hour(
    row: Dict[str, Any],
    limit: Optional[HeatLimit],
    *,
    activity: str = "general",
    travel_mode: Optional[str] = None,
    cold_sensitive: bool = False,
) -> Hour:
    h = row["h"]
    w = h.get("weather") or {}
    feels = row["feels"]
    uv = _num(w.get("uv_index"))
    rain = _num(w.get("precipitation_probability_percent"))
    code = w.get("weather_code")
    air = air_words(h.get("air_quality"))
    air_level = air["level"] if air else None
    wbgt = _num(((h.get("risk") or {}).get("drivers") or {}).get("wbgt_proxy_c"))

    kind, reasons = "ok", []

    def worse(k: str, why: str) -> None:
        nonlocal kind
        if RANK[k] > RANK[kind]:
            kind = k
        if why not in reasons:
            reasons.append(why)

    # Heat, against the person's own limit.
    if feels is not None and limit is not None:
        if feels >= limit.limit_c:
            worse("avoid", f"Feels {feels:.0f}°, above your {limit.limit_c:.0f}° limit")
        elif feels >= limit.caution_c:
            worse("care", f"Feels {feels:.0f}°, close to your {limit.limit_c:.0f}° limit")
    elif feels is not None and feels >= 38:
        worse("avoid", f"Feels {feels:.0f}°")
    elif feels is not None and feels >= 32:
        worse("care", f"Feels {feels:.0f}°")

    # Cold: against the person's own cold limit when we have one.
    cold_lim = getattr(limit, "cold", None)
    if cold_lim is not None:
        cold_care, cold_avoid = cold_lim.limit_c, cold_lim.avoid_c
    else:
        cold_care = COLD_CARE_C + (2 if cold_sensitive else 0)
        cold_avoid = COLD_AVOID_C + (2 if cold_sensitive else 0)
    if feels is not None and feels < cold_avoid:
        worse("avoid", f"Feels {feels:.0f}°, very cold")
    elif feels is not None and feels < cold_care:
        worse("care", f"Feels {feels:.0f}°, cold" + (
            f", below your {cold_care:.0f}° cold limit" if cold_lim is not None else ""))

    # Outdoor work: the work-rest pattern can be stricter than the feels-like.
    pattern = None
    if activity == "work":
        pattern = work_rest(wbgt, work_shift(limit))
        if pattern is None and feels is not None and limit is not None:
            pattern = ("stop" if feels >= limit.limit_c else
                       "30/30" if feels >= limit.caution_c else "normal")
        if pattern and pattern != "normal":
            worse(WORK_KIND[pattern], "Heat stress too high for steady work"
                  if WORK_KIND[pattern] == "avoid" else "Needs rest breaks")

    # Air.
    if air_level in BAD_AIR:
        worse("care", air["label"])
    elif air_level in POOR_AIR and activity in ("exercise", "work"):
        worse("care", air["label"])

    # Sun.
    if uv is not None and uv >= 8 and activity in ("exercise", "errands", "general", "work") or (
            uv is not None and uv >= 8 and activity == "travel" and travel_mode in ("walk", "two_wheeler")):
        if kind == "ok":
            reasons.append("Very strong sun")

    # Storms and rain.
    if code in STORM_CODES:
        worse("care", "Thunderstorm likely")
    elif rain is not None and rain >= 70:
        reasons.append("Rain likely")

    # Travelling by car with AC: one level softer for heat (not for storms).
    if activity == "travel" and travel_mode == "car_ac" and kind != "ok" and \
            not any("Thunderstorm" in r for r in reasons):
        kind = "care" if kind == "avoid" else "ok"
        reasons.append("AC car keeps you cool; the walk to it and waiting are the risk")

    return Hour(hour=row["hour"], kind=kind, feels=feels, reasons=reasons, work=pattern,
                uv=uv, rain=rain, air=air["label"] if air else None,
                condition_label=w.get("condition_label"))


# ---------------------------------------------------------------- windows

TITLES = {"ok": "Safe", "care": "Take care", "avoid": "Avoid"}


def _span(a: int, b: int) -> str:
    return f"{hour_label(a)}–{hour_label((b + 1) % 24)}"


def windows(hours: Sequence[Hour]) -> List[Dict[str, Any]]:
    """Consecutive waking hours with the same verdict, in plain words."""
    out: List[Dict[str, Any]] = []
    for h in hours:
        if out and out[-1]["kind"] == h.kind and out[-1]["to"] == h.hour - 1:
            w = out[-1]
            w["to"] = h.hour
            w["_hours"].append(h)
        else:
            out.append({"kind": h.kind, "from": h.hour, "to": h.hour, "_hours": [h]})
    # One-hour 'take care' blips between two 'avoid' stretches read as noise:
    # fold them in (the safer side).
    for i, w in enumerate(out):
        if w["kind"] == "care" and w["from"] == w["to"] and 0 < i < len(out) - 1 and \
                out[i - 1]["kind"] == "avoid" and out[i + 1]["kind"] == "avoid":
            w["kind"] = "avoid"
    merged: List[Dict[str, Any]] = []
    for w in out:
        if merged and merged[-1]["kind"] == w["kind"] and merged[-1]["to"] == w["from"] - 1:
            merged[-1]["to"] = w["to"]
            merged[-1]["_hours"] += w["_hours"]
        else:
            merged.append(w)
    result = []
    for w in merged:
        hs = w.pop("_hours")
        feels = [h.feels for h in hs if h.feels is not None]
        why: List[str] = []
        for h in hs:
            for r in h.reasons:
                # Keep the distinct kinds of reason, worst feels-like first.
                key = r.split(",")[-1].strip() if r.startswith("Feels") else r
                if not any((x.split(",")[-1].strip() if x.startswith("Feels") else x) == key for x in why):
                    why.append(r)
        if feels and any(r.startswith("Feels") for r in why):
            top = max(feels) if w["kind"] != "ok" or max(feels) >= 20 else min(feels)
            why = [_feels_reason(top, why)] + [r for r in why if not r.startswith("Feels")]
        if w["kind"] == "avoid":
            why = [r for r in why if r != "Needs rest breaks"]
        result.append({
            "kind": w["kind"],
            "title": TITLES[w["kind"]],
            "from": w["from"],
            "to": w["to"],
            "from_label": hour_label(w["from"]),
            "to_label": hour_label((w["to"] + 1) % 24),
            "span": _span(w["from"], w["to"]),
            "hours": w["to"] - w["from"] + 1,
            "feels_min_c": round(min(feels)) if feels else None,
            "feels_max_c": round(max(feels)) if feels else None,
            "reasons": why[:3],
        })
    return result


def _feels_reason(top: float, why: List[str]) -> str:
    sample = next(r for r in why if r.startswith("Feels"))
    rest = sample.split(",", 1)[1].strip() if "," in sample else ""
    return f"Feels up to {top:.0f}°" + (f", {rest}" if rest else "")


def summary(ws: Sequence[Dict[str, Any]], *, today: bool, first_hour: Optional[int]) -> str:
    """'Safe until 10 AM · Avoid 12–5 PM · Safe again after 6 PM'."""
    if not ws:
        return "No more daytime hours to plan today" if today else "No forecast for this day yet"
    if len(ws) == 1:
        return {"ok": "Safe all day", "care": "Take care all day",
                "avoid": "Avoid long stretches outside all day"}[ws[0]["kind"]]
    parts = []
    seen_ok = False
    for i, w in enumerate(ws):
        if w["kind"] == "ok":
            if i == 0:
                parts.append(f"Safe until {w['to_label']}")
            elif i == len(ws) - 1:
                parts.append(("Safe again after " if seen_ok else "Safe after ") + w["from_label"])
            else:
                parts.append(f"Safe {w['span']}")
            seen_ok = True
        else:
            parts.append(f"{w['title']} {w['span']}")
    return " · ".join(parts)


# ---------------------------------------------------------------- best time

COST = {"ok": 0.0, "care": 3.0, "avoid": 10.0}


def _cost(h: Hour) -> float:
    c = COST[h.kind]
    if h.feels is not None:
        c += abs(h.feels - 24) / 12  # prefer the most comfortable of the safe hours
    if h.rain is not None and h.rain >= 70:
        c += 0.8
    if any(r.endswith("sun") for r in h.reasons):
        c += 0.5
    if h.hour < 6 or h.hour >= 21:
        c += 0.6  # very early or late: fine, but not the first suggestion
    return c


def best_slots(hours: Sequence[Hour], duration_h: float) -> Dict[str, Any]:
    """Best and next-best start for a task of duration_h hours (rounded up),
    plus the stretch to avoid. Only consecutive waking hours count."""
    n = max(1, int(-(-duration_h // 1)))  # ceil
    runs: List[List[Hour]] = []
    for h in hours:
        if runs and runs[-1][-1].hour == h.hour - 1:
            runs[-1].append(h)
        else:
            runs.append([h])
    slots = []
    for run in runs:
        for i in range(0, len(run) - n + 1):
            seg = run[i:i + n]
            slots.append((sum(_cost(x) for x in seg), seg))
    if not slots:
        return {"fits": False, "best": None, "next": None, "worst": None}
    slots.sort(key=lambda s: (s[0], s[1][0].hour))

    def pack(seg: List[Hour]) -> Dict[str, Any]:
        worst = max(seg, key=lambda x: RANK[x.kind]).kind
        feels = [x.feels for x in seg if x.feels is not None]
        return {
            "from": seg[0].hour,
            "to": seg[-1].hour,
            "span": _span(seg[0].hour, seg[-1].hour),
            "kind": worst,
            "verdict": {"ok": "Good time", "care": "OK with care",
                        "avoid": "Not safe. Postpone if you can"}[worst],
            "feels_max_c": round(max(feels)) if feels else None,
        }

    best = slots[0][1]
    nxt = next((s for _, s in slots if s[-1].hour < best[0].hour - 1 or s[0].hour > best[-1].hour + 1), None)
    worst = max(slots, key=lambda s: (s[0], -s[1][0].hour))[1]
    return {
        "fits": True,
        "best": pack(best),
        "next": pack(nxt) if nxt else None,
        "worst": pack(worst) if RANK[pack(worst)["kind"]] > 0 else None,
    }


def work_plan(hours: Sequence[Hour]) -> List[Dict[str, Any]]:
    """Outdoor work: consecutive hours with the same work-rest pattern."""
    plan: List[Dict[str, Any]] = []
    for h in hours:
        if not h.work:
            continue
        if plan and plan[-1]["pattern"] == h.work and plan[-1]["to"] == h.hour - 1:
            plan[-1]["to"] = h.hour
        else:
            plan.append({"pattern": h.work, "from": h.hour, "to": h.hour})
    for p in plan:
        p["span"] = _span(p["from"], p["to"])
        p["kind"] = WORK_KIND[p["pattern"]]
        p["text"] = WORK_TEXT[p["pattern"]]
    return plan


# ---------------------------------------------------------------- tips

def tips(activity: str, travel_mode: Optional[str], ws: Sequence[Dict[str, Any]],
         slots: Dict[str, Any], hours: Sequence[Hour]) -> List[str]:
    worst = max((w["kind"] for w in ws), key=RANK.get, default="ok")
    out: List[str] = []
    ok = [w for w in ws if w["kind"] == "ok"]
    avoid = [w for w in ws if w["kind"] == "avoid"]
    hot = any(h.feels is not None and h.feels >= 30 for h in hours)
    cold = any(h.feels is not None and h.feels < COLD_CARE_C for h in hours)
    best = (slots or {}).get("best")

    if best and best["kind"] != "ok" and ok:
        total = sum(w["hours"] for w in ok)
        out.append(f"No single safe stretch is long enough. Split it: {total} safe hour"
                   f"{'s' if total != 1 else ''} in all ({', '.join(w['span'] for w in ok)}).")
    if avoid and activity != "general":
        spans = " and ".join(w["span"] for w in avoid)
        doing = {"work": "work outside", "travel": "travel", "exercise": "exercise",
                 "errands": "go out"}[activity]
        out.append(f"If you have to {doing} {spans}: keep it short, stay in shade and stop "
                   f"every 20 minutes to cool down and drink.")

    if activity == "travel":
        if travel_mode in ("walk", "two_wheeler") and hot:
            out.append("Cover your head and neck, wear loose light clothes and carry a full "
                       "water bottle. Pick shaded roads.")
        if travel_mode == "two_wheeler" and hot:
            out.append("At signals, stop in shade if you can. A wet cloth on the neck helps.")
        if travel_mode == "bus" and hot:
            out.append("Waiting at the stop is the hottest part: wait in shade, and carry water.")
        if travel_mode == "car_ac":
            out.append("Never leave children or pets in a parked car, even for a few minutes.")
    elif activity == "work":
        if hot:
            out.append("Drink about a cup of water every 15–20 minutes, even if not thirsty. "
                       "Add ORS or a pinch of salt on long hot shifts.")
            out.append("Work in pairs and watch each other: confusion, no sweat or fainting "
                       "is an emergency.")
            out.append("Do the heaviest jobs in the safest hours; keep the hottest hours for "
                       "light or shaded work.")
    elif activity == "exercise":
        if hot:
            out.append("Go easier than usual and stop if you feel dizzy or sick. Drink before, "
                       "during and after.")
        if any(h.air in ("Polluted air", "Very polluted air", "Hazardous air") for h in hours):
            out.append("Air is polluted at times: exercise indoors or keep it light.")
    elif activity == "errands":
        if hot and worst != "ok":
            out.append("Combine trips and go in the safe hours. Carry water and an umbrella "
                       "for shade.")

    if cold:
        out.append("Dress in layers and cover head, hands and feet; early morning is the "
                   "coldest time.")
    if any(any(r.endswith("sun") for r in h.reasons) for h in hours) and hot:
        out.append("The sun is very strong around midday: hat, sunglasses and sunscreen.")
    if not out:
        out.append("Nothing special needed. Drink water through the day.")
    return out[:5]


# ---------------------------------------------------------------- build

def build(
    *, forecast: Dict[str, Any], today: Optional[str], limit_for_day,
    activity: str = "general", travel_mode: Optional[str] = None,
    duration_h: float = 1.0, days: int = 3, cold_sensitive: bool = False,
) -> Dict[str, Any]:
    """limit_for_day(i, day_high) -> HeatLimit for day i (0 = today)."""
    activity = activity if activity in ACTIVITIES else "general"
    if activity != "travel":
        travel_mode = None
    elif travel_mode not in TRAVEL_MODES:
        travel_mode = "two_wheeler"
    fc_days = forecast.get("days") or []
    if today:
        fc_days = [d for d in fc_days if (d.get("date") or "") >= today] or fc_days
    out_days = []
    for i, d in enumerate(fc_days[:max(1, min(days, 7))]):
        rows = [r for r in _today_rows(d) if AWAKE[0] <= r["hour"] < AWAKE[1]]
        dd = d.get("daily") or {}
        lim = limit_for_day(i, _num(dd.get("max_temperature_c"))) if limit_for_day else None
        hours = [judge_hour(r, lim, activity=activity, travel_mode=travel_mode,
                            cold_sensitive=cold_sensitive) for r in rows]
        ws = windows(hours)
        slots = best_slots(hours, duration_h)
        out_days.append({
            "date": d.get("date"),
            "label": "Today" if i == 0 else "Tomorrow" if i == 1 else None,
            "limit_c": round(lim.limit_c, 1) if lim else None,
            "summary": summary(ws, today=i == 0, first_hour=rows[0]["hour"] if rows else None),
            "status": max((w["kind"] for w in ws), key=RANK.get, default="ok"),
            "safe_hours": sum(w["hours"] for w in ws if w["kind"] == "ok"),
            "windows": ws,
            "slots": slots,
            "work_plan": work_plan(hours) if activity == "work" else [],
            "tips": tips(activity, travel_mode, ws, slots, hours),
            "hours": [h.to_dict() for h in hours],
        })
    return {
        "activity": activity,
        "activity_label": ACTIVITIES[activity],
        "travel_mode": travel_mode,
        "travel_mode_label": TRAVEL_MODES.get(travel_mode) if travel_mode else None,
        "duration_h": duration_h,
        "days": out_days,
    }


def morning_message(day: Dict[str, Any]) -> Optional[Dict[str, str]]:
    """Text for the morning push, or None on a day with nothing to avoid."""
    if not day or day.get("status") == "ok":
        return None
    ws = day.get("windows") or []
    avoid = [w for w in ws if w["kind"] == "avoid"]
    ok = [w for w in ws if w["kind"] == "ok"]
    if avoid:
        top = max((w.get("feels_max_c") or 0) for w in avoid)
        title = f"Avoid being out {' and '.join(w['span'] for w in avoid)}"
        body = f"Feels up to {top}° then." if top else ""
    else:
        care = [w for w in ws if w["kind"] == "care"]
        title = f"Take care outside {' and '.join(w['span'] for w in care)}"
        body = ""
    if ok:
        body = (body + " Safe: " + ", ".join(w["span"] for w in ok) + ".").strip()
    else:
        body = (body + " No fully safe hours today: keep time outside short.").strip()
    return {"title": title, "body": body}
