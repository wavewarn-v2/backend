"""
WaveWarn V1.2 heat metrics.

Provides:
    - Celsius / Fahrenheit conversion
    - Heat Index (HI)
    - Shade / outdoor WBGT estimate
    - Combined WaveWarn heat-risk tier

Important:
    HI and WBGT are environmental heat-stress indicators.
    Personalized adaptation is intentionally NOT implemented here.

All public metric functions return Celsius unless otherwise noted.
"""

from typing import Optional
import math


# ---------------------------------------------------------------------------
# Unit conversion
# ---------------------------------------------------------------------------

def c_to_f(c: float) -> float:
    """Convert Celsius to Fahrenheit."""
    return float(c) * 9.0 / 5.0 + 32.0


def f_to_c(f: float) -> float:
    """Convert Fahrenheit to Celsius."""
    return (float(f) - 32.0) * 5.0 / 9.0


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _clamp_rh(rh: float) -> float:
    """Keep relative humidity inside the physical 0-100% range."""
    return max(0.0, min(100.0, float(rh)))


def _safe_float(value: Optional[float]) -> Optional[float]:
    """Convert a value to float safely."""
    if value is None:
        return None

    try:
        value = float(value)

        if not math.isfinite(value):
            return None

        return value

    except (TypeError, ValueError):
        return None


# ---------------------------------------------------------------------------
# Heat Index
# ---------------------------------------------------------------------------

def heat_index_c(
    t_c: Optional[float],
    rh: Optional[float],
) -> Optional[float]:
    """
    Calculate Heat Index using the NWS/Rothfusz regression.

    Parameters
    ----------
    t_c:
        Air temperature in Celsius.

    rh:
        Relative humidity in percent.

    Returns
    -------
    Optional[float]
        Heat Index in Celsius.
    """

    t = _safe_float(t_c)
    r = _safe_float(rh)

    if t is None or r is None:
        return None

    r = _clamp_rh(r)

    t_f = c_to_f(t)

    # Outside the main Rothfusz applicability range.
    if t_f < 80.0 or r < 40.0:
        fallback_f = t_f + 0.02 * r
        return f_to_c(fallback_f)

    # NWS/Rothfusz coefficients.
    c1 = -42.379
    c2 = 2.04901523
    c3 = 10.14333127
    c4 = -0.22475541
    c5 = -0.00683783
    c6 = -0.05481717
    c7 = 0.00122874
    c8 = 0.00085282
    c9 = -0.00000199

    hi_f = (
        c1
        + c2 * t_f
        + c3 * r
        + c4 * t_f * r
        + c5 * (t_f ** 2)
        + c6 * (r ** 2)
        + c7 * (t_f ** 2) * r
        + c8 * t_f * (r ** 2)
        + c9 * (t_f ** 2) * (r ** 2)
    )

    # Low-RH adjustment.
    if r < 13.0 and 80.0 <= t_f <= 112.0:
        inner = (17.0 - abs(t_f - 95.0)) / 17.0

        if inner > 0:
            adjustment = (
                ((13.0 - r) / 4.0)
                * (inner ** 0.5)
            )

            hi_f -= adjustment

    # High-RH adjustment.
    if r > 85.0 and 80.0 <= t_f <= 87.0:
        hi_f += (
            0.02
            * (r - 85.0)
            * (87.0 - t_f)
        )

    return f_to_c(hi_f)


# ---------------------------------------------------------------------------
# Natural wet-bulb approximation
# ---------------------------------------------------------------------------

def _wet_bulb_stull_c(
    t_c: float,
    rh: float,
) -> float:
    """
    Estimate natural wet-bulb temperature using the Stull approximation.

    Uses:
        - air temperature
        - relative humidity

    This is an approximation and is not a direct instrument measurement.
    """

    t = float(t_c)
    r = _clamp_rh(rh)

    tw = (
        t * math.atan(
            0.151977 * math.sqrt(r + 8.313659)
        )
        + math.atan(t + r)
        - math.atan(r - 1.676331)
        + 0.00391838
        * (r ** 1.5)
        * math.atan(0.023101 * r)
        - 4.686035
    )

    return tw


# ---------------------------------------------------------------------------
# Globe temperature approximation
# ---------------------------------------------------------------------------

def _globe_temperature_estimate_c(
    t_c: float,
    solar_radiation_w_m2: Optional[float],
    wind_speed_m_s: Optional[float],
) -> float:
    """
    Estimate globe temperature from available weather variables.

    This is an engineering approximation.

    Inputs:
        t_c:
            Air temperature in Celsius.

        solar_radiation_w_m2:
            Shortwave solar radiation in W/m².

        wind_speed_m_s:
            Wind speed in m/s.

    Notes:
        A measured globe temperature is preferable for official WBGT.
        WaveWarn V1.2 does not currently have measured globe temperature,
        so this provides a practical model-based estimate.
    """

    solar = (
        0.0
        if solar_radiation_w_m2 is None
        else max(0.0, float(solar_radiation_w_m2))
    )

    wind = (
        1.0
        if wind_speed_m_s is None
        else max(0.1, float(wind_speed_m_s))
    )

    # Approximate solar heating contribution.
    #
    # The effect is intentionally bounded because this is an estimate,
    # not a physical globe-temperature measurement.
    solar_effect = 0.020 * math.sqrt(solar)

    # Wind reduces radiative globe heating.
    wind_factor = 1.0 / (1.0 + 0.08 * wind)

    globe_delta = solar_effect * wind_factor

    return t_c + globe_delta


# ---------------------------------------------------------------------------
# WBGT
# ---------------------------------------------------------------------------

def wbgt_shade_c(
    t_c: Optional[float],
    rh: Optional[float],
    wind_speed_m_s: Optional[float] = None,
    solar_radiation_w_m2: Optional[float] = None,
) -> Optional[float]:
    """
    Estimate environmental WBGT.

    Parameters
    ----------
    t_c:
        Air temperature in Celsius.

    rh:
        Relative humidity in percent.

    wind_speed_m_s:
        Wind speed in metres/second.

    solar_radiation_w_m2:
        Shortwave solar radiation in W/m².

    Returns
    -------
    Optional[float]
        Estimated WBGT in Celsius.

    Method
    ------
    Natural wet-bulb temperature is estimated from temperature/RH.

    Globe temperature is estimated when solar radiation and wind are
    available.

    The WBGT estimate then uses:

        WBGT = 0.7 * Tw + 0.2 * Tg + 0.1 * Tdb

    This is an environmental estimate rather than a measured official
    WBGT value.

    Important:
        For true outdoor WBGT measurements, globe temperature or a
        validated radiation/globe model should be used.
    """

    t = _safe_float(t_c)
    r = _safe_float(rh)

    if t is None or r is None:
        return None

    r = _clamp_rh(r)

    tw = _wet_bulb_stull_c(t, r)

    # Estimate globe temperature using whatever environmental inputs
    # are available.
    tg = _globe_temperature_estimate_c(
        t_c=t,
        solar_radiation_w_m2=solar_radiation_w_m2,
        wind_speed_m_s=wind_speed_m_s,
    )

    wbgt = (
        0.7 * tw
        + 0.2 * tg
        + 0.1 * t
    )

    return wbgt


# ---------------------------------------------------------------------------
# Risk tiers
# ---------------------------------------------------------------------------

_TIER_ORDER = {
    "unknown": 0,
    "safe": 1,
    "caution": 2,
    "risk": 3,
    "extreme": 4,
}


def _tier_from_hi(hi_c: Optional[float]) -> str:
    """
    Convert Heat Index in Celsius to a WaveWarn heat tier.
    """

    if hi_c is None:
        return "unknown"

    if hi_c < 27.0:
        return "safe"

    if hi_c < 33.0:
        return "caution"

    if hi_c < 41.0:
        return "risk"

    return "extreme"


def _tier_from_wbgt(wbgt_c: Optional[float]) -> str:
    """
    Convert estimated WBGT in Celsius to a WaveWarn heat tier.
    """

    if wbgt_c is None:
        return "unknown"

    if wbgt_c < 25.0:
        return "safe"

    if wbgt_c < 28.0:
        return "caution"

    if wbgt_c < 30.5:
        return "risk"

    return "extreme"


def tier_from_heat(
    hi_c: Optional[float],
    wbgt_c: Optional[float],
) -> str:
    """
    Combine Heat Index and WBGT.

    The more severe environmental indicator determines the final
    WaveWarn heat-risk tier.
    """

    if hi_c is None and wbgt_c is None:
        return "unknown"

    hi_tier = _tier_from_hi(hi_c)
    wbgt_tier = _tier_from_wbgt(wbgt_c)

    return max(
        (hi_tier, wbgt_tier),
        key=lambda tier: _TIER_ORDER[tier],
    )