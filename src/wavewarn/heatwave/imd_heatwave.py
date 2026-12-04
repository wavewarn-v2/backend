# src/wavewarn/heatwave/imd_heatwave.py
"""
Meteorological heatwave rules, kept separate from body heat stress.

India: IMD-style criteria (WaveWarn estimate, NOT an official declaration).
  A day is only eligible once Tmax reaches the region threshold:
      plains 40 C, coastal 37 C, hilly 30 C.
  Departure from the local normal Tmax:
      4.5 to 6.4 C above normal  -> heatwave
      more than 6.4 C above      -> severe heatwave
  Absolute path (plains only), regardless of normal:
      Tmax >= 45 C -> heatwave,  Tmax >= 47 C -> severe heatwave
  Coastal: departure >= 4.5 C counts once Tmax >= 37 C (the coastal threshold).
  Warm night (flag): Tmax at or above the region threshold and Tmin
      4.5-6.4 C above normal (warm) or more than 6.4 C above (very warm).
  IMD declares a heatwave when criteria hold at 2+ stations of a
  sub-division on 2 consecutive days. WaveWarn forecasts one point, so it
  uses 2 consecutive days at that point.

Elsewhere: a clearly labelled percentile rule until each country's official
definition is added: Tmax at or above the local 90th percentile for that
time of year, for 3+ consecutive days.

Normals come from heatwave.climatology (1981-2010, ERA5). Check IMD's
current criteria before relying on this: IMD has said it may revise them.
"""
from __future__ import annotations

from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional

REGION_THRESHOLDS_C = {"plains": 40.0, "coastal": 37.0, "hilly": 30.0}
HEATWAVE_DEPARTURE_C = 4.5
SEVERE_DEPARTURE_C = 6.4  # severe is strictly greater than this
PLAINS_ABSOLUTE_HEATWAVE_C = 45.0
PLAINS_ABSOLUTE_SEVERE_C = 47.0
IMD_MIN_DAYS = 2
PERCENTILE_MIN_DAYS = 3

RULE_IMD = "imd_style"
RULE_PERCENTILE = "percentile_p90"
RULE_IMD_ABSOLUTE_ONLY = "imd_style_absolute_only"

DAY_STATUSES = ("none", "heatwave", "severe_heatwave", "unknown")


@dataclass
class DayHeatwave:
    status: str  # none | heatwave | severe_heatwave | unknown
    basis: Optional[str]  # departure | absolute | percentile | None
    eligible: bool  # Tmax reached the region threshold (IMD) / p90 (percentile)
    normal_max_c: Optional[float]
    departure_c: Optional[float]
    threshold_c: Optional[float]
    warm_night: Optional[str]  # None | warm_night | very_warm_night
    normal_min_c: Optional[float]
    min_departure_c: Optional[float]

    @property
    def is_heatwave_day(self) -> bool:
        return self.status in ("heatwave", "severe_heatwave")

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)


def _r(x: Optional[float]) -> Optional[float]:
    return None if x is None else round(float(x), 1)


def normalize_region(region_type: Optional[str]) -> str:
    r = (region_type or "plains").strip().lower()
    return r if r in REGION_THRESHOLDS_C else "plains"


def _warm_night(
    tmax: Optional[float],
    tmin: Optional[float],
    normal_min: Optional[float],
    threshold: float,
) -> tuple[Optional[str], Optional[float]]:
    if tmin is None or normal_min is None:
        return None, None
    dep = tmin - normal_min
    if tmax is None or tmax < threshold:
        return None, dep
    if dep > SEVERE_DEPARTURE_C:
        return "very_warm_night", dep
    if dep >= HEATWAVE_DEPARTURE_C:
        return "warm_night", dep
    return None, dep


def classify_day_imd(
    tmax: Optional[float],
    normal_max: Optional[float],
    *,
    region_type: str = "plains",
    tmin: Optional[float] = None,
    normal_min: Optional[float] = None,
) -> DayHeatwave:
    """IMD-style status for one day at one point."""
    region = normalize_region(region_type)
    threshold = REGION_THRESHOLDS_C[region]
    night, min_dep = _warm_night(tmax, tmin, normal_min, threshold)

    def out(status, basis, eligible, dep):
        return DayHeatwave(
            status=status,
            basis=basis,
            eligible=eligible,
            normal_max_c=_r(normal_max),
            departure_c=_r(dep),
            threshold_c=threshold,
            warm_night=night,
            normal_min_c=_r(normal_min),
            min_departure_c=_r(min_dep),
        )

    if tmax is None:
        return out("unknown", None, False, None)

    eligible = tmax >= threshold
    dep = None if normal_max is None else tmax - normal_max

    # Absolute path (plains only), works even without a normal.
    if region == "plains" and tmax >= PLAINS_ABSOLUTE_SEVERE_C:
        return out("severe_heatwave", "absolute", True, dep)
    if region == "plains" and tmax >= PLAINS_ABSOLUTE_HEATWAVE_C:
        absolute = "heatwave"
    else:
        absolute = None

    if dep is not None and eligible:
        if dep > SEVERE_DEPARTURE_C:
            return out("severe_heatwave", "departure", True, dep)
        if dep >= HEATWAVE_DEPARTURE_C:
            return out("heatwave", "departure", True, dep)

    if absolute:
        return out("heatwave", "absolute", True, dep)

    if dep is None and eligible:
        # Hot enough to matter, but without a normal we cannot tell.
        return out("unknown", None, True, None)

    return out("none", None, eligible, dep)


def classify_day_percentile(
    tmax: Optional[float],
    normal_max: Optional[float],
    p90_max: Optional[float],
) -> DayHeatwave:
    """Percentile rule used outside India."""
    dep = None if (tmax is None or normal_max is None) else tmax - normal_max
    base = dict(
        normal_max_c=_r(normal_max),
        departure_c=_r(dep),
        threshold_c=_r(p90_max),
        warm_night=None,
        normal_min_c=None,
        min_departure_c=None,
    )
    if tmax is None or p90_max is None:
        return DayHeatwave(status="unknown", basis=None, eligible=False, **base)
    hot = tmax >= p90_max
    return DayHeatwave(
        status="heatwave" if hot else "none",
        basis="percentile" if hot else None,
        eligible=hot,
        **base,
    )


def find_spells(days: List[Dict[str, Any]], min_days: int) -> List[Dict[str, Any]]:
    """
    Consecutive runs of heatwave days (dicts with 'date' and 'heatwave' ->
    DayHeatwave.to_dict()). Runs shorter than min_days are not spells.
    """
    spells: List[Dict[str, Any]] = []
    run: List[Dict[str, Any]] = []

    def close():
        if len(run) >= min_days:
            spells.append(_spell(run))

    for d in days:
        hw = d.get("heatwave") or {}
        if hw.get("status") in ("heatwave", "severe_heatwave"):
            run.append(d)
        else:
            close()
            run = []
    close()
    return spells


def find_runs(days: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """Every consecutive run of heatwave days, including 1-day runs."""
    return find_spells(days, 1)


def _spell(run: List[Dict[str, Any]]) -> Dict[str, Any]:
    severe_days = [d for d in run if d["heatwave"]["status"] == "severe_heatwave"]
    deps = [d["heatwave"]["departure_c"] for d in run if d["heatwave"]["departure_c"] is not None]
    peak = max(
        run,
        key=lambda d: (
            d["heatwave"]["status"] == "severe_heatwave",
            d.get("max_temperature_c") or -999.0,
        ),
    )
    return {
        "start_date": run[0]["date"],
        "end_date": run[-1]["date"],
        "days": len(run),
        "category": "severe_heatwave" if severe_days else "heatwave",
        "severe_days": len(severe_days),
        "max_departure_c": max(deps) if deps else None,
        "peak_date": peak["date"],
        "peak_max_temperature_c": peak.get("max_temperature_c"),
    }


def _max_consecutive_severe(run_days: List[Dict[str, Any]]) -> int:
    best = cur = 0
    for d in run_days:
        if d["heatwave"]["status"] == "severe_heatwave":
            cur += 1
            best = max(best, cur)
        else:
            cur = 0
    return best


LEVEL_RANK = {"green": 0, "yellow": 1, "orange": 2, "red": 3}
LEVEL_ACTION = {
    "green": "No action needed",
    "yellow": "Be aware",
    "orange": "Be prepared",
    "red": "Take action",
}


def _judge_run(run: List[Dict[str, Any]]) -> tuple[str, str]:
    """IMD-style colour for one consecutive run of heatwave days."""
    n = len(run)
    sev = _max_consecutive_severe(run)
    if sev > 2:
        return "red", f"Severe heatwave on {sev} days in a row."
    if n > 6:
        return "red", f"{n} heatwave days in a row."
    if sev >= 2:
        return "orange", "Severe heatwave on 2 days in a row."
    if n >= 4:
        return "orange", f"{n} heatwave days in a row."
    if n >= 2:
        return "yellow", f"Heatwave conditions on {n} days in a row."
    if sev == 1:
        return "yellow", "One severe heatwave day."
    return "yellow", "One heatwave day."


def day_alert_levels(days: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    """
    IMD-style colour for each day (WaveWarn estimate). Every day in a run of
    heatwave days gets the colour of the whole run:
      red:    severe heatwave on more than 2 consecutive days, or more than
              6 heatwave days in a row
      orange: severe heatwave on 2 consecutive days, or 4+ heatwave days
      yellow: any other heatwave day (IMD's yellow needs 2 days; WaveWarn
              also flags a single day so a 45 C day is never shown green)
      green:  not a heatwave day
    """
    out: List[Dict[str, Any]] = []
    run: List[int] = []

    def flush():
        if not run:
            return
        lv, why = _judge_run([days[i] for i in run])
        for i in run:
            out[i] = {"level": lv, "action": LEVEL_ACTION[lv], "reason": why}

    for i, d in enumerate(days):
        status = (d.get("heatwave") or {}).get("status")
        if status == "unknown":
            out.append({"level": "unknown", "action": None,
                        "reason": "Not enough data to judge."})
        else:
            out.append({"level": "green", "action": LEVEL_ACTION["green"],
                        "reason": "No heatwave."})
        if status in ("heatwave", "severe_heatwave"):
            run.append(i)
        else:
            flush()
            run = []
    flush()
    return out


def alert_level(days: List[Dict[str, Any]]) -> Dict[str, Any]:
    """Highest day colour in the forecast window, with its reason and first date."""
    levels = day_alert_levels(days)
    best = {"level": "green", "action": LEVEL_ACTION["green"],
            "reason": "No heatwave days in the forecast.", "date": None}
    for d, lv in zip(days, levels):
        if LEVEL_RANK.get(lv["level"], -1) > LEVEL_RANK[best["level"]]:
            best = dict(lv, date=d.get("date"))
    return best
