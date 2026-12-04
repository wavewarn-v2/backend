# src/wavewarn/heatwave/heat_score.py
"""
Hourly heat assessment built ONLY on heatwave_math (the single heat engine).

The 0-100 score is a DISPLAY scale, not a validated universal index. It is
anchored so that the tier boundaries sit exactly on 20 / 40 / 60 / 80:

    score  0-19 safe | 20-39 caution | 40-59 moderate | 60-79 high | 80-100 extreme

so a tier and its score can never disagree. The upper anchors (HI 65 C,
WBGT proxy 36 C) are only the end of the display scale.
"""
import math
from typing import Any, Dict, List, Optional, Tuple

from .heatwave_math import calculate_hourly_heat_metrics

# (value, score) anchors. Tier thresholds come from heatwave_math:
#   Heat Index  26.7 / 32.2 / 40.6 / 54.4     WBGT proxy  23 / 26 / 29 / 32
_HI_POINTS: List[Tuple[float, float]] = [
    (15.0, 0.0), (26.7, 20.0), (32.2, 40.0), (40.6, 60.0), (54.4, 80.0), (65.0, 100.0),
]
_WBGT_POINTS: List[Tuple[float, float]] = [
    (15.0, 0.0), (23.0, 20.0), (26.0, 40.0), (29.0, 60.0), (32.0, 80.0), (36.0, 100.0),
]


def _interp(value: float, points: List[Tuple[float, float]]) -> float:
    if value <= points[0][0]:
        return points[0][1]
    for (x0, y0), (x1, y1) in zip(points, points[1:]):
        if value == x1:
            return y1
        if value < x1:
            return y0 + (value - x0) * (y1 - y0) / (x1 - x0)
    return points[-1][1]


def display_heat_stress_score(
    heat_index_c: Optional[float],
    wbgt_proxy_c: Optional[float],
) -> int:
    """0-100 display score from the stronger of the two indicators."""
    scores = []
    if heat_index_c is not None:
        scores.append(_interp(float(heat_index_c), _HI_POINTS))
    if wbgt_proxy_c is not None:
        scores.append(_interp(float(wbgt_proxy_c), _WBGT_POINTS))
    if not scores:
        return 0
    # floor (with a tiny epsilon) so 59.99 never rounds up into the next tier
    return int(math.floor(max(scores) + 1e-9))


def hourly_heat_assessment(
    temperature_c: Optional[float],
    relative_humidity_percent: Optional[float],
    wind_speed_kmh: Optional[float] = None,
    solar_radiation_wm2: Optional[float] = None,
) -> Dict[str, Any]:
    """
    One hour of heat risk. Missing temperature/humidity gives tier "unknown"
    (never "safe") so a data gap cannot look like a safe hour.
    """
    if temperature_c is None or relative_humidity_percent is None:
        return {
            "score": 0,
            "tier": "unknown",
            "heat_index_c": None,
            "wbgt_proxy_c": None,
            "apparent_temperature_c": None,
        }

    m = calculate_hourly_heat_metrics(
        temperature_c=float(temperature_c),
        relative_humidity_percent=float(relative_humidity_percent),
        wind_speed_kmh=None if wind_speed_kmh is None else float(wind_speed_kmh),
        solar_radiation_wm2=None if solar_radiation_wm2 is None else float(solar_radiation_wm2),
    )

    return {
        "score": display_heat_stress_score(m.heat_index_c, m.wbgt_proxy_c),
        "tier": m.primary_tier,
        "heat_index_c": m.heat_index_c,
        "wbgt_proxy_c": m.wbgt_proxy_c,
        "apparent_temperature_c": m.apparent_temperature_c,
    }
