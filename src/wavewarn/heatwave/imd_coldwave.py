# src/wavewarn/heatwave/imd_coldwave.py
"""
Cold-wave rules, the cold-side twin of imd_heatwave.py.

India: IMD-style criteria (WaveWarn estimate, NOT an official declaration).
  A day is only eligible once Tmin falls to the region threshold:
      plains 10 C, coastal 15 C, hilly 0 C.
  Departure of Tmin from the local normal Tmin:
      4.5 to 6.4 C below normal  -> cold wave
      more than 6.4 C below      -> severe cold wave
  Absolute path (plains only), regardless of normal:
      Tmin <= 4 C -> cold wave,  Tmin <= 2 C -> severe cold wave
  Cold day (flag, plains and coastal): Tmin is above the threshold but Tmax is
      4.5-6.4 C below normal (cold day) or more than 6.4 C below (severe).
      Uses the Tmax normal.
  IMD declares cold waves per sub-division; WaveWarn forecasts one point and,
  as for heatwaves, needs 2 consecutive days for a spell.

Elsewhere: a clearly labelled departure rule until each country's official
definition is added: Tmin at least 5 C below the local normal for 3+ days.

Normals come from heatwave.climatology (1981-2010, ERA5). Check IMD's
current criteria before relying on this.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

COLD_REGION_THRESHOLDS_C = {"plains": 10.0, "coastal": 15.0, "hilly": 0.0}
COLD_DEPARTURE_C = 4.5
SEVERE_COLD_DEPARTURE_C = 6.4  # severe is strictly more than this below normal
PLAINS_ABSOLUTE_COLD_C = 4.0
PLAINS_ABSOLUTE_SEVERE_COLD_C = 2.0
OUTSIDE_INDIA_DEPARTURE_C = 5.0

COLD_IMD_MIN_DAYS = 2
COLD_OTHER_MIN_DAYS = 3

COLD_RULE_IMD = "imd_style_cold"
COLD_RULE_IMD_ABSOLUTE_ONLY = "imd_style_cold_absolute_only"
COLD_RULE_DEPARTURE = "departure_5c"

COLD_LEVEL_RANK = {"green": 0, "yellow": 1, "orange": 2, "red": 3}
COLD_LEVEL_ACTION = {
    "green": "No action needed",
    "yellow": "Be aware",
    "orange": "Be prepared",
    "red": "Take action",
}


@dataclass
class DayColdwave:
    status: str  # none | cold_wave | severe_cold_wave | unknown
    basis: Optional[str]  # departure | absolute | None
    eligible: bool
    normal_min_c: Optional[float]
    min_departure_c: Optional[float]
    threshold_c: Optional[float]
    cold_day: Optional[str]  # None | cold_day | severe_cold_day
    max_departure_c: Optional[float]

    @property
    def is_cold_wave_day(self) -> bool:
        return self.status in ("cold_wave", "severe_cold_wave")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _r(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 1)


def _region(region_type: Optional[str]) -> str:
    r = (region_type or "plains").strip().lower()
    return r if r in COLD_REGION_THRESHOLDS_C else "plains"


def _cold_day(tmin, tmax, normal_max, threshold, region):
    if tmax is None or normal_max is None:
        return None, None
    dep = tmax - normal_max
    if region == "hilly" or tmin is None or tmin <= threshold:
        return None, dep
    if dep < -SEVERE_COLD_DEPARTURE_C:
        return "severe_cold_day", dep
    if dep <= -COLD_DEPARTURE_C:
        return "cold_day", dep
    return None, dep


def classify_day_cold_imd(
    tmin: Optional[float],
    normal_min: Optional[float],
    *,
    region_type: str = "plains",
    tmax: Optional[float] = None,
    normal_max: Optional[float] = None,
) -> DayColdwave:
    """IMD-style cold-wave status for one day at one point."""
    region = _region(region_type)
    threshold = COLD_REGION_THRESHOLDS_C[region]
    cday, max_dep = _cold_day(tmin, tmax, normal_max, threshold, region)

    def out(status, basis, eligible, dep):
        return DayColdwave(
            status=status, basis=basis, eligible=eligible,
            normal_min_c=_r(normal_min), min_departure_c=_r(dep),
            threshold_c=threshold, cold_day=cday, max_departure_c=_r(max_dep),
        )

    if tmin is None:
        return out("unknown", None, False, None)

    eligible = tmin <= threshold
    dep = None if normal_min is None else tmin - normal_min

    if region == "plains" and tmin <= PLAINS_ABSOLUTE_SEVERE_COLD_C:
        return out("severe_cold_wave", "absolute", True, dep)
    absolute = "cold_wave" if region == "plains" and tmin <= PLAINS_ABSOLUTE_COLD_C else None

    if dep is not None and eligible:
        if dep < -SEVERE_COLD_DEPARTURE_C:
            return out("severe_cold_wave", "departure", True, dep)
        if dep <= -COLD_DEPARTURE_C:
            return out("cold_wave", "departure", True, dep)

    if absolute:
        return out("cold_wave", "absolute", True, dep)
    if dep is None and eligible:
        return out("unknown", None, True, None)
    return out("none", None, eligible, dep)


def classify_day_cold_departure(
    tmin: Optional[float], normal_min: Optional[float]
) -> DayColdwave:
    """Rule used outside India: Tmin 5 C or more below the local normal."""
    if tmin is None or normal_min is None:
        return DayColdwave("unknown", None, False, _r(normal_min), None, None, None, None)
    dep = tmin - normal_min
    cold = dep <= -OUTSIDE_INDIA_DEPARTURE_C
    return DayColdwave(
        status="cold_wave" if cold else "none",
        basis="departure" if cold else None,
        eligible=cold,
        normal_min_c=_r(normal_min),
        min_departure_c=_r(dep),
        threshold_c=_r(normal_min - OUTSIDE_INDIA_DEPARTURE_C),
        cold_day=None,
        max_departure_c=None,
    )


def _is_cold(d: Dict[str, Any]) -> bool:
    return (d.get("coldwave") or {}).get("status") in ("cold_wave", "severe_cold_wave")


def find_cold_spells(days: List[Dict[str, Any]], min_days: int) -> List[Dict[str, Any]]:
    spells, run = [], []

    def close():
        if len(run) >= min_days:
            severe = [d for d in run if d["coldwave"]["status"] == "severe_cold_wave"]
            coldest = min(run, key=lambda d: d.get("min_temperature_c")
                          if d.get("min_temperature_c") is not None else 999.0)
            spells.append({
                "start_date": run[0]["date"],
                "end_date": run[-1]["date"],
                "days": len(run),
                "category": "severe_cold_wave" if severe else "cold_wave",
                "severe_days": len(severe),
                "coldest_date": coldest["date"],
                "coldest_min_temperature_c": coldest.get("min_temperature_c"),
            })

    for d in days:
        if _is_cold(d):
            run.append(d)
        else:
            close()
            run = []
    close()
    return spells


def _judge_cold_run(run: List[Dict[str, Any]]) -> tuple[str, str]:
    n = len(run)
    best = cur = 0
    for d in run:
        cur = cur + 1 if d["coldwave"]["status"] == "severe_cold_wave" else 0
        best = max(best, cur)
    if best > 2:
        return "red", f"Severe cold wave on {best} days in a row."
    if n > 6:
        return "red", f"{n} cold-wave days in a row."
    if best >= 2:
        return "orange", "Severe cold wave on 2 days in a row."
    if n >= 4:
        return "orange", f"{n} cold-wave days in a row."
    if n >= 2:
        return "yellow", f"Cold-wave conditions on {n} days in a row."
    if best == 1:
        return "yellow", "One severe cold-wave day."
    return "yellow", "One cold-wave day."


def cold_day_levels(days: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Colour for each day; every day in a run gets the colour of the whole run."""
    out: List[Dict[str, Any]] = []
    run: List[int] = []

    def flush():
        if run:
            lv, why = _judge_cold_run([days[i] for i in run])
            for i in run:
                out[i] = {"level": lv, "action": COLD_LEVEL_ACTION[lv], "reason": why}

    for i, d in enumerate(days):
        status = (d.get("coldwave") or {}).get("status")
        if status == "unknown":
            out.append({"level": "unknown", "action": None, "reason": "Not enough data to judge."})
        else:
            out.append({"level": "green", "action": COLD_LEVEL_ACTION["green"],
                        "reason": "No cold wave."})
        if _is_cold(d):
            run.append(i)
        else:
            flush()
            run = []
    flush()
    return out


def cold_alert_level(days: List[Dict[str, Any]], levels=None) -> Dict[str, Any]:
    levels = levels if levels is not None else cold_day_levels(days)
    best = {"level": "green", "action": COLD_LEVEL_ACTION["green"],
            "reason": "No cold-wave days in the forecast.", "date": None}
    for d, lv in zip(days, levels):
        if COLD_LEVEL_RANK.get(lv["level"], -1) > COLD_LEVEL_RANK[best["level"]]:
            best = dict(lv, date=d.get("date"))
    return best


COLD_ADVICE = {
    "yellow": "Cold nights ahead. Wear layers, keep babies and older people warm, "
              "and never use a coal or wood heater in a closed room.",
    "orange": "Cold wave. Stay indoors in the early morning, cover head, hands and feet, "
              "check on older neighbours, and ventilate any room with a heater.",
    "red": "Severe cold wave. Avoid going out at night and early morning, watch for "
           "shivering, numbness or confusion (hypothermia: call 108 or 112), and never "
           "sleep with a coal heater burning.",
}


def evaluate_coldwave(
    days: List[Dict[str, Any]],
    normals,
    *,
    is_india: bool,
    region_type: str = "plains",
) -> Dict[str, Any]:
    """
    Adds day["coldwave"] and day["cold_alert"] to each day dict (needs 'date',
    'min_temperature_c', 'max_temperature_c') and returns the window summary.
    """
    if is_india:
        rule = COLD_RULE_IMD if normals is not None else COLD_RULE_IMD_ABSOLUTE_ONLY
        min_days = COLD_IMD_MIN_DAYS
    elif normals is not None:
        rule = COLD_RULE_DEPARTURE
        min_days = COLD_OTHER_MIN_DAYS
    else:
        for d in days:
            d["coldwave"] = None
            d["cold_alert"] = None
        return {"rule": None, "alert": None, "spells": [], "cold_days": [], "advice": None}

    for d in days:
        n = normals.for_date(d["date"]) if normals is not None else None
        if is_india:
            cw = classify_day_cold_imd(
                d.get("min_temperature_c"), n.tmin_mean_c if n else None,
                region_type=region_type, tmax=d.get("max_temperature_c"),
                normal_max=n.tmax_mean_c if n else None,
            )
        else:
            cw = classify_day_cold_departure(d.get("min_temperature_c"),
                                             n.tmin_mean_c if n else None)
        d["coldwave"] = cw.to_dict()

    levels = cold_day_levels(days)
    for d, lv in zip(days, levels):
        d["cold_alert"] = lv
    alert = cold_alert_level(days, levels)
    return {
        "rule": rule,
        "region_type": region_type,
        "alert": alert,
        "spells": find_cold_spells(days, min_days),
        "cold_days": [{"date": d["date"], "type": d["coldwave"]["cold_day"]}
                      for d in days if d["coldwave"].get("cold_day")],
        "advice": COLD_ADVICE.get(alert["level"]),
        "note": "WaveWarn estimate from the forecast, not an official IMD warning.",
    }
