# src/wavewarn/utils/heat_math.py
"""
COMPATIBILITY LAYER - not a second heat model any more.

All heat maths and thresholds now live in ONE place:
    wavewarn/heatwave/heatwave_math.py

This module keeps the old function names (heat_index_c, wbgt_shade_c,
tier_from_heat, c_to_f, f_to_c) so existing routes keep working, but every
call is delegated to heatwave_math. Tier names are the single 5-level set:
    safe < caution < moderate < high < extreme

Behaviour change vs the old file: thresholds are the documented heatwave_math
ones (e.g. a heat index of 41-54 C is now "high"; it used to be "extreme").

Personalised adaptation is intentionally NOT implemented here.
"""
import math
from typing import Optional

from ..heatwave.heatwave_math import (
    TIER_ORDER,
    heat_index_c as _heat_index_c,
    heat_index_tier,
    wbgt_proxy_c as _wbgt_proxy_c,
    wbgt_proxy_tier,
)


def c_to_f(c: float) -> float:
    """Convert Celsius to Fahrenheit."""
    return float(c) * 9.0 / 5.0 + 32.0


def f_to_c(f: float) -> float:
    """Convert Fahrenheit to Celsius."""
    return (float(f) - 32.0) * 5.0 / 9.0


def _safe_float(value: Optional[float]) -> Optional[float]:
    if value is None:
        return None
    try:
        value = float(value)
    except (TypeError, ValueError):
        return None
    return value if math.isfinite(value) else None


def heat_index_c(
    t_c: Optional[float],
    rh: Optional[float],
) -> Optional[float]:
    """Heat Index in Celsius, or None when an input is missing."""
    t, r = _safe_float(t_c), _safe_float(rh)
    if t is None or r is None:
        return None
    return _heat_index_c(t, r)


def wbgt_shade_c(
    t_c: Optional[float],
    rh: Optional[float],
    wind_speed_m_s: Optional[float] = None,
    solar_radiation_w_m2: Optional[float] = None,
) -> Optional[float]:
    """
    WBGT proxy in Celsius (an estimate, not a measured WBGT).

    With no solar radiation given it behaves as a shade estimate.
    NOTE: wind here is in m/s (old signature); it is converted to km/h for
    heatwave_math.
    """
    t, r = _safe_float(t_c), _safe_float(rh)
    if t is None or r is None:
        return None

    wind_ms = _safe_float(wind_speed_m_s)
    wind_kmh = None if wind_ms is None else wind_ms * 3.6

    return _wbgt_proxy_c(t, r, wind_kmh, _safe_float(solar_radiation_w_m2))


def tier_from_heat(
    hi_c: Optional[float],
    wbgt_c: Optional[float],
) -> str:
    """
    The more severe of the Heat Index tier and the WBGT-proxy tier.
    Returns "unknown" only when BOTH inputs are missing.
    """
    tiers = []
    if hi_c is not None:
        tiers.append(heat_index_tier(hi_c))
    if wbgt_c is not None:
        tiers.append(wbgt_proxy_tier(wbgt_c))

    if not tiers:
        return "unknown"

    return max(tiers, key=lambda tier: TIER_ORDER[tier])
