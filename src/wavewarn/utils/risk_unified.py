# src/wavewarn/utils/risk_unified.py
"""
Combine a heat tier and an AQI tier into one exposure score/tier.

ONE TIER VOCABULARY (same as heatwave_math):
    unknown < safe < caution < moderate < high < extreme
The old label "risk" is accepted as an alias of "high".

DESIGN DECISIONS (tune here):
- An unknown tier is NOT treated as "no risk"; the known hazard is used alone.
- The combined tier is never lower than the worst single hazard. A dangerous
  heat day must not be diluted just because the air is clean. The weighted
  score stays as a 0-100 index.
- AQI labels map onto the common scale as listed in AQI_TO_COMMON.
"""
from typing import Tuple

COMMON_ORDER = {
    "unknown": 0,
    "safe": 1,
    "caution": 2,
    "moderate": 3,
    "high": 4,
    "extreme": 5,
}

# Old label -> current label.
LEGACY_ALIASES = {"risk": "high"}

# AQI vocabulary (see utils/aqi.py::aqi_tier) -> common scale.
# AQI "moderate" is a different word from the common tier "moderate":
# the AQI label is translated, the common label is kept as is.
AQI_TO_COMMON = {
    "good": "safe",
    "unhealthy_for_sensitive": "moderate",
    "unhealthy": "high",
    "very_unhealthy": "extreme",
    "hazardous": "extreme",
}
AQI_MODERATE_TO_COMMON = "caution"   # AQI 51-100

# Worst-last ordering of AQI labels, for picking the worst AQI tier of a day.
AQI_ORDER = ["unknown", "good", "moderate", "unhealthy_for_sensitive",
             "unhealthy", "very_unhealthy", "hazardous"]

_SCORE = {"unknown": 0, "safe": 20, "caution": 40, "moderate": 60,
          "high": 80, "extreme": 100}


def normalize_tier(tier: str, *, is_aqi: bool = False) -> str:
    """
    Map a heat or AQI label onto the common scale.

    The word "moderate" exists in both vocabularies with different meanings, so
    callers say which one they hold: is_aqi=True for AQI labels.
    """
    t = (tier or "unknown").strip().lower()

    if is_aqi:
        if t == "moderate":
            return AQI_MODERATE_TO_COMMON
        if t in AQI_TO_COMMON:
            return AQI_TO_COMMON[t]
        return "unknown"

    t = LEGACY_ALIASES.get(t, t)
    if t in COMMON_ORDER:
        return t
    if t in AQI_TO_COMMON:           # unambiguous AQI labels are still accepted
        return AQI_TO_COMMON[t]
    return "unknown"


def tier_to_score(tier: str, *, is_aqi: bool = False) -> int:
    return _SCORE[normalize_tier(tier, is_aqi=is_aqi)]


def worse_tier(a: str, b: str) -> str:
    """Worse of two heat/common-scale tiers."""
    a, b = normalize_tier(a), normalize_tier(b)
    return a if COMMON_ORDER[a] >= COMMON_ORDER[b] else b


def worse_aqi_tier(a: str, b: str) -> str:
    """Worse of two AQI labels (keeps the AQI vocabulary)."""
    ia = AQI_ORDER.index(a) if a in AQI_ORDER else 0
    ib = AQI_ORDER.index(b) if b in AQI_ORDER else 0
    return a if ia >= ib else b


def _tier_from_score(score: int) -> str:
    if score >= 90:
        return "extreme"
    if score >= 70:
        return "high"
    if score >= 50:
        return "moderate"
    if score >= 30:
        return "caution"
    if score > 0:
        return "safe"
    return "unknown"


def combine_tiers(
    heat_tier: str,
    aqi_tier: str,
    w_heat: float = 0.6,
    w_aqi: float = 0.4,
) -> Tuple[int, str]:
    """
    Returns (score 0..100, tier on the common scale).

    heat_tier  : a heat tier (safe/caution/moderate/high/extreme/unknown).
    aqi_tier   : an AQI label (good/moderate/unhealthy/...); a common-scale
                 label such as "high" is also accepted.
    """
    h = normalize_tier(heat_tier)

    a_raw = (aqi_tier or "unknown").strip().lower()
    if a_raw in ("moderate",) or a_raw in AQI_TO_COMMON:
        a = normalize_tier(a_raw, is_aqi=True)
    else:
        a = normalize_tier(a_raw)

    if h == "unknown" and a == "unknown":
        return 0, "unknown"

    if h == "unknown":
        score = _SCORE[a]
    elif a == "unknown":
        score = _SCORE[h]
    else:
        total = float(w_heat) + float(w_aqi)
        if total <= 0:
            w_heat, w_aqi, total = 0.5, 0.5, 1.0
        score = round((w_heat * _SCORE[h] + w_aqi * _SCORE[a]) / total)

    tier = _tier_from_score(score)
    # Never report less than the worst individual hazard.
    tier = worse_tier(tier, worse_tier(h, a))
    return score, tier
