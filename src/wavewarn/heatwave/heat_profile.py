"""
Personal heat limit: the feels-like temperature above which heat starts to
be risky for one person.

Everyone in a city sees the same weather, but not the same risk. The limit
starts from a healthy, used-to-the-heat adult and moves down (or a little
up) for the things heat-health guidance names as risk factors:

* acclimatisation - the body takes about 1-2 weeks to adjust to hotter
  weather, so someone who arrived recently from a cooler place is at more
  risk than a local; people from places with mild summers are less used
  to heat at all,
* age - children and older adults handle heat less well,
* health - heart, blood pressure, diabetes, kidney and lung conditions and
  pregnancy raise heat risk (and some medicines do too),
* routine - hard work outside adds body heat; commuting adds exposure,
* cooling at home - without a cool place to recover, especially at night,
  heat builds up over days,
* how the person says they handle heat.

The numbers are starting points, not a medical model: each step is
explained to the user, and they can be tuned with feedback later.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional

BASE_LIMIT_C = 39.0  # feels-like, healthy adult used to the local heat
MIN_LIMIT_C = 32.0  # "extreme caution" starts around a 32° feels-like
MAX_LIMIT_C = 44.0
CAUTION_BAND_C = 3.0  # within this many degrees below the limit: take care
ACCLIMATISE_DAYS = 14

AGES = ("child", "adult", "middle", "older")
HEALTH = ("heart", "bp", "diabetes", "kidney", "lung", "pregnant", "medicines")
ROUTINES = ("outdoor", "commute", "indoor", "student")
COOLING = ("ac", "cooler", "fan", "none")
TOLERANCE = ("low", "average", "high")

HEALTH_WORDS = {
    "heart": "heart condition",
    "bp": "blood pressure",
    "diabetes": "diabetes",
    "kidney": "kidney condition",
    "lung": "asthma or lung condition",
    "pregnant": "pregnancy",
    "medicines": "daily medicines",
}


@dataclass
class HeatLimit:
    limit_c: float
    base_c: float
    reasons: List[Dict[str, Any]] = field(default_factory=list)

    @property
    def caution_c(self) -> float:
        return self.limit_c - CAUTION_BAND_C

    def to_dict(self) -> Dict[str, Any]:
        return {
            "limit_c": round(self.limit_c, 1),
            "caution_c": round(self.caution_c, 1),
            "base_c": self.base_c,
            "reasons": self.reasons,
            "group": "higher_risk" if self.limit_c <= 35.5 else
                     "some_risk" if self.limit_c < self.base_c else "usual",
        }


def _pick(value: Optional[str], allowed) -> Optional[str]:
    v = (value or "").strip().lower()
    return v if v in allowed else None


def parse_health(value: Optional[str]) -> List[str]:
    out = []
    for part in (value or "").replace(";", ",").split(","):
        p = part.strip().lower()
        if p in HEALTH and p not in out:
            out.append(p)
    return out


def compute_limit(
    *,
    age: Optional[str] = None,
    health: Optional[List[str]] = None,
    routine: Optional[str] = None,
    cooling: Optional[str] = None,
    tolerance: Optional[str] = None,
    home_summer_high_c: Optional[float] = None,
    home_month_high_c: Optional[float] = None,
    place_high_c: Optional[float] = None,
    days_here: Optional[int] = None,
) -> HeatLimit:
    """Work out the personal limit and why.

    home_summer_high_c: normal high of the hottest month where the person
    usually lives. home_month_high_c: the home's normal high for this month.
    place_high_c: today's forecast high where the person is now.
    days_here: days since arriving (None = lives here).
    """
    reasons: List[Dict[str, Any]] = []

    def add(delta: float, text: str) -> None:
        if delta:
            reasons.append({"delta": round(delta, 1), "text": text})

    age = _pick(age, AGES)
    routine = _pick(routine, ROUTINES)
    cooling = _pick(cooling, COOLING)
    tolerance = _pick(tolerance, TOLERANCE)
    health = [h for h in (health or []) if h in HEALTH]

    # What heat the body is used to over a lifetime.
    if home_summer_high_c is not None:
        if home_summer_high_c < 30:
            add(-2, f"Your home town has mild summers (about {home_summer_high_c:.0f}°)")
        elif home_summer_high_c < 34:
            add(-1, f"Your home town's summers are moderate (about {home_summer_high_c:.0f}°)")
        elif home_summer_high_c >= 39:
            add(+1, f"You are used to hot summers at home (about {home_summer_high_c:.0f}°)")

    # Recent arrival from a cooler place: the body has not adjusted yet.
    if (days_here is not None and days_here < ACCLIMATISE_DAYS
            and home_month_high_c is not None and place_high_c is not None):
        gap = place_high_c - home_month_high_c
        if gap > 2:
            left = 1 - max(0, days_here) / ACCLIMATISE_DAYS
            delta = -min(5.0, gap * 0.5) * left
            if delta <= -0.5:
                add(round(delta), f"Here is {gap:.0f}° hotter than home right now, and your body "
                                  f"needs about 2 weeks to adjust (day {max(0, days_here) + 1})")

    if age == "older":
        add(-4, "Aged 60 or more: the body sweats less and feels thirst later")
    elif age == "middle":
        add(-1, "Aged 45 to 60")
    elif age == "child":
        add(-2, "Children heat up faster and need reminders to drink")

    if health:
        words = ", ".join(HEALTH_WORDS[h] for h in health)
        add(-min(5, 2 * len(health)), f"Health: {words}")

    if routine == "outdoor":
        add(-2, "Hard work outdoors adds body heat")
    elif routine in ("commute", "student"):
        add(-1, "Time outside travelling or at school")

    if cooling == "ac":
        add(+1, "AC at home helps the body recover")
    elif cooling == "fan":
        add(-1, "Only a fan at home: little relief on hot nights")
    elif cooling == "none":
        add(-2, "No cooling at home: heat builds up over hot days")

    if tolerance == "low":
        add(-2, "You said you feel heat easily")
    elif tolerance == "high":
        add(+1, "You said you handle heat well")

    total = sum(r["delta"] for r in reasons)
    limit = max(MIN_LIMIT_C, min(MAX_LIMIT_C, BASE_LIMIT_C + total))
    reasons.sort(key=lambda r: r["delta"])
    return HeatLimit(limit_c=limit, base_c=BASE_LIMIT_C, reasons=reasons)


def home_climate(normals) -> Optional[Dict[str, Any]]:
    """Summer high and 12 monthly normal highs from climate normals."""
    if normals is None or not getattr(normals, "by_doy", None):
        return None
    # Month of each day of a non-leap year.
    month_len = [31, 28, 31, 30, 31, 30, 31, 31, 30, 31, 30, 31]
    months: List[List[float]] = [[] for _ in range(12)]
    doy = 1
    for m, n in enumerate(month_len):
        for _ in range(n):
            dn = normals.by_doy.get(doy)
            if dn is not None:
                months[m].append(dn.tmax_mean_c)
            doy += 1
    monthly = [round(sum(v) / len(v), 1) if v else None for v in months]
    known = [x for x in monthly if x is not None]
    if not known:
        return None
    return {"summer_high_c": max(known), "monthly_high_c": monthly}
