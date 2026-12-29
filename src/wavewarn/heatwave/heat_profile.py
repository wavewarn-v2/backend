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

The same idea works for cold: a personal cold limit, the feels-like at or
below which cold starts to be risky for this person (see compute_cold_limit).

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
# "What heat are you used to?" - the first setup question. Each answer
# stands for a typical summer high where the person grew up or has lived
# most of their life, used when no home town was picked.
USED_TO_SUMMER_HIGH_C = {
    "very_hot": 42.0,  # e.g. Delhi, Nagpur, Riyadh, Phoenix
    "hot": 37.0,       # e.g. Chennai, Hyderabad, Dubai coast, Bangkok
    "warm": 32.0,      # e.g. Bengaluru, Mumbai, Nairobi, Sydney
    "mild": 27.0,      # e.g. Shimla, London summer, Paris
    "cool": 22.0,      # e.g. Scotland, Oslo, Wellington
}
# "Over the last two weeks, have you been in heat like this?"
RECENT = ("used", "some", "new")

HEALTH_WORDS = {
    "heart": "heart condition",
    "bp": "blood pressure",
    "diabetes": "diabetes",
    "kidney": "kidney condition",
    "lung": "asthma or lung condition",
    "pregnant": "pregnancy",
    "medicines": "daily medicines",
}


# ---------------------------------------------------------------- cold
COLD_BASE_C = 10.0       # feels-like: below this a healthy adult used to mild winters takes care
COLD_MIN_C, COLD_MAX_C = 0.0, 18.0
COLD_AVOID_BAND_C = 7.0  # this far below the cold limit: avoid long spells outside
# "What winters are you used to?"
COLD_USED_TO = {
    "very_cold": -4.0,  # snow, frost most nights (Kashmir, Moscow, Toronto)
    "cold": -2.0,       # near freezing some nights (Delhi in January, London)
    "cool": 0.0,        # cool nights, never freezing (Bengaluru, Pune)
    "warm": 3.0,        # it never really gets cold (Chennai, Mumbai, Singapore)
}
WARMTH = ("heater", "blankets", "none")  # how the person keeps warm at home
WORRIES = ("heat", "cold", "both")


@dataclass
class ColdLimit:
    limit_c: float
    base_c: float = COLD_BASE_C
    reasons: List[Dict[str, Any]] = field(default_factory=list)
    asked: bool = False  # the person answered the cold questions

    @property
    def avoid_c(self) -> float:
        return self.limit_c - COLD_AVOID_BAND_C

    def to_dict(self) -> Dict[str, Any]:
        return {"limit_c": round(self.limit_c, 1), "avoid_c": round(self.avoid_c, 1),
                "asked": self.asked,
                "base_c": self.base_c, "reasons": self.reasons,
                "group": "higher_risk" if self.limit_c >= 14 else
                         "some_risk" if self.limit_c > self.base_c else "usual"}


def compute_cold_limit(
    *,
    age: Optional[str] = None,
    health: Optional[List[str]] = None,
    routine: Optional[str] = None,
    cold_used_to: Optional[str] = None,
    warmth: Optional[str] = None,
    cold_tolerance: Optional[str] = None,
) -> ColdLimit:
    """Feels-like at or below which cold is risky for this person, and why.
    A higher limit means the person feels cold sooner."""
    reasons: List[Dict[str, Any]] = []

    def add(delta: float, text: str) -> None:
        if delta:
            reasons.append({"delta": round(delta, 1), "text": text})

    cold_used_to = _pick(cold_used_to, COLD_USED_TO)
    if cold_used_to:
        add(COLD_USED_TO[cold_used_to], {
            "very_cold": "You are used to freezing winters",
            "cold": "You are used to cold winters",
            "cool": "",
            "warm": "Where you come from it never really gets cold",
        }[cold_used_to])
    age = _pick(age, AGES)
    if age == "older":
        add(3, "Aged 60 or more: the body keeps less heat and feels cold later")
    elif age == "child":
        add(1, "Children lose heat faster")
    elif age == "middle":
        add(1, "Aged 45 to 60")
    risky = [h for h in (health or []) if h in ("heart", "bp", "lung", "diabetes", "kidney")]
    if risky:
        add(min(3, len(risky)), "Health: " + ", ".join(HEALTH_WORDS[h] for h in risky)
            + " (cold strains the heart and lungs)")
    if _pick(routine, ROUTINES) == "outdoor":
        add(1, "Long hours outdoors")
    elif _pick(routine, ROUTINES) in ("commute", "student"):
        add(1, "Time outside early and late, when it is coldest")
    warmth = _pick(warmth, WARMTH)
    if warmth == "heater":
        add(-1, "A heater at home helps the body recover")
    elif warmth == "none":
        add(2, "No way to warm up at home: cold builds up over cold nights")
    tol = _pick(cold_tolerance, TOLERANCE)
    if tol == "low":
        add(2, "You said you feel cold easily")
    elif tol == "high":
        add(-2, "You said you handle cold well")
    total = sum(r["delta"] for r in reasons)
    limit = max(COLD_MIN_C, min(COLD_MAX_C, COLD_BASE_C + total))
    reasons.sort(key=lambda r: -r["delta"])
    return ColdLimit(limit_c=limit, reasons=reasons,
                     asked=any(x is not None for x in (cold_used_to, warmth, tol)))


@dataclass
class HeatLimit:
    limit_c: float
    base_c: float
    reasons: List[Dict[str, Any]] = field(default_factory=list)
    cold: Optional[ColdLimit] = None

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
            **({"cold": self.cold.to_dict()} if self.cold else {}),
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
    used_to: Optional[str] = None,
    recent: Optional[str] = None,
    cold_used_to: Optional[str] = None,
    warmth: Optional[str] = None,
    cold_tolerance: Optional[str] = None,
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
    used_to = _pick(used_to, USED_TO_SUMMER_HIGH_C)
    recent = _pick(recent, RECENT)
    if home_summer_high_c is None and used_to:
        home_summer_high_c = USED_TO_SUMMER_HIGH_C[used_to]
    if home_month_high_c is None and home_summer_high_c is not None and used_to:
        home_month_high_c = home_summer_high_c

    # What heat the body is used to over a lifetime.
    if home_summer_high_c is not None:
        if home_summer_high_c < 25:
            add(-3, f"You are used to cool summers (about {home_summer_high_c:.0f}°)")
        elif home_summer_high_c < 30:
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

    # Heat in the last two weeks (the person's own answer).
    adjusting = any("needs about 2 weeks" in r["text"] for r in reasons)
    if recent == "new" and not adjusting:
        add(-3, "Heat like this is new to you: the body needs about 2 weeks to adjust")
    elif recent == "some" and not adjusting:
        add(-1, "You have had only some hot days lately")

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
    cold = compute_cold_limit(age=age, health=health, routine=routine,
                              cold_used_to=cold_used_to, warmth=warmth,
                              cold_tolerance=cold_tolerance)
    return HeatLimit(limit_c=limit, base_c=BASE_LIMIT_C, reasons=reasons, cold=cold)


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
