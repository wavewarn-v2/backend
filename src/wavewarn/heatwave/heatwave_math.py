#src/wavewarn/heatwave/heatwave_math.py

"""
WaveWarn Heatwave Mathematics

This module contains heatwave-specific calculations.

Important:
- This is intentionally separate from routes/risk.py.
- The general risk model and its score are not reused here.
- Heatwave detection needs to consider heat stress, intensity,
  nighttime recovery, and persistence.
- Heat Index is used as one heat-stress indicator.
- "WBGT proxy" here is explicitly an estimate/proxy, not an
  instrument-measured or ISO-compliant WBGT value.

The model is designed so local climatology/anomaly information can
be added later without rewriting the rest of the heatwave pipeline.
"""

from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Optional


# ---------------------------------------------------------------------------
# Heatwave tier ordering
# ---------------------------------------------------------------------------

TIER_ORDER = {
    "safe": 0,
    "caution": 1,
    "moderate": 2,
    "high": 3,
    "extreme": 4,
}


# ---------------------------------------------------------------------------
# Heat Index
# ---------------------------------------------------------------------------

def heat_index_c(
    temperature_c: float,
    relative_humidity_percent: float,
) -> float:
    """
    Calculate Heat Index using the Rothfusz regression.

    The calculation is based on the commonly used NWS heat-index
    formulation. It is primarily intended for hot/humid conditions.

    For conditions outside the useful heat-index range, the function
    returns a conservative approximation based on air temperature and
    humidity rather than pretending the regression is valid everywhere.

    Returns:
        Heat Index in degrees Celsius.
    """

    t_c = float(temperature_c)
    rh = float(relative_humidity_percent)

    rh = max(0.0, min(100.0, rh))

    # Convert Celsius -> Fahrenheit.
    t_f = (t_c * 9.0 / 5.0) + 32.0

    # Below the normal heat-index operating range, air temperature is
    # a safer baseline than extrapolating the regression.
    if t_f < 80.0:
        return round(t_c, 2)

    # Rothfusz regression.
    hi_f = (
        -42.379
        + 2.04901523 * t_f
        + 10.14333127 * rh
        - 0.22475541 * t_f * rh
        - 0.00683783 * t_f * t_f
        - 0.05481717 * rh * rh
        + 0.00122874 * t_f * t_f * rh
        + 0.00085282 * t_f * rh * rh
        - 0.00000199 * t_f * t_f * rh * rh
    )

    # Low-humidity adjustment.
    if rh < 13.0 and 80.0 <= t_f <= 112.0:
        adjustment = (
            ((13.0 - rh) / 4.0)
            * math.sqrt((17.0 - abs(t_f - 95.0)) / 17.0)
        )
        hi_f -= adjustment

    # High-humidity adjustment.
    elif rh > 85.0 and 80.0 <= t_f <= 87.0:
        adjustment = (
            ((rh - 85.0) / 10.0)
            * ((87.0 - t_f) / 5.0)
        )
        hi_f += adjustment

    hi_c = (hi_f - 32.0) * 5.0 / 9.0

    return round(hi_c, 2)


# ---------------------------------------------------------------------------
# Apparent temperature
# ---------------------------------------------------------------------------

def apparent_temperature_c(
    temperature_c: float,
    relative_humidity_percent: float,
    wind_speed_kmh: float | None = None,
) -> float:
    """
    Estimate apparent temperature.

    This uses a Steadman-style apparent-temperature approximation
    incorporating temperature, water-vapour pressure and wind.

    It is useful as a supporting heat-stress indicator.

    Returns:
        Approximate apparent temperature in degrees Celsius.
    """

    t = float(temperature_c)
    rh = max(0.0, min(100.0, float(relative_humidity_percent)))

    wind_kmh = 0.0 if wind_speed_kmh is None else max(
        0.0,
        float(wind_speed_kmh),
    )

    wind_ms = wind_kmh / 3.6

    # Saturation vapour pressure approximation in hPa.
    saturation_vapour_pressure = 6.105 * math.exp(
        (17.27 * t) / (237.7 + t)
    )

    vapour_pressure = (
        saturation_vapour_pressure * rh / 100.0
    )

    apparent = (
        t
        + 0.33 * vapour_pressure
        - 0.70 * wind_ms
        - 4.00
    )

    return round(apparent, 2)


# ---------------------------------------------------------------------------
# Estimated outdoor heat-stress proxy
# ---------------------------------------------------------------------------

def wbgt_proxy_c(
    temperature_c: float,
    relative_humidity_percent: float,
    wind_speed_kmh: float | None = None,
    solar_radiation_wm2: float | None = None,
) -> float:
    """
    Estimate an outdoor heat-stress value using a simplified WBGT proxy.

    IMPORTANT:
    This is NOT a measured WBGT and is NOT a replacement for an
    instrument-based ISO WBGT calculation.

    The proxy:
    - estimates natural wet-bulb temperature from temperature/RH
    - estimates solar/radiative loading from shortwave radiation
    - applies a simple outdoor weighting

    It is intended for relative forecasting and ranking inside WaveWarn.
    """

    t = float(temperature_c)
    rh = max(0.0, min(100.0, float(relative_humidity_percent)))

    wind = 0.0 if wind_speed_kmh is None else max(
        0.0,
        float(wind_speed_kmh),
    )

    solar = 0.0 if solar_radiation_wm2 is None else max(
        0.0,
        float(solar_radiation_wm2),
    )

    # Stull-style wet-bulb approximation.
    twb = (
        t * math.atan(0.151977 * math.sqrt(rh + 8.313659))
        + math.atan(t + rh)
        - math.atan(rh - 1.676331)
        + 0.00391838 * (rh ** 1.5)
        * math.atan(0.023101 * rh)
        - 4.686035
    )

    # Approximate radiative loading.
    #
    # 0.0 W/m² means little direct solar contribution.
    # ~800 W/m² represents strong daytime solar loading.
    solar_fraction = min(1.0, solar / 800.0)

    # Wind slightly reduces the proxy's radiative/convective load.
    wind_fraction = min(1.0, wind / 20.0)

    # Approximate globe-temperature increment.
    globe_increment = (
        6.0 * solar_fraction
        - 1.5 * wind_fraction
    )

    globe_temperature = t + globe_increment

    wbgt = (
        0.70 * twb
        + 0.20 * globe_temperature
        + 0.10 * t
    )

    return round(wbgt, 2)


# ---------------------------------------------------------------------------
# Heat Index tier
# ---------------------------------------------------------------------------

def heat_index_tier(heat_index_celsius: float) -> str:
    """
    Convert Heat Index to a transparent public-risk tier.

    Thresholds correspond approximately to the familiar NWS Heat Index
    bands after conversion from Fahrenheit to Celsius.

    These are used as one input to WaveWarn, NOT as a universal global
    heatwave definition.
    """

    hi = float(heat_index_celsius)

    if hi >= 54.4:
        return "extreme"

    if hi >= 40.6:
        return "high"

    if hi >= 32.2:
        return "moderate"

    if hi >= 26.7:
        return "caution"

    return "safe"


# ---------------------------------------------------------------------------
# WBGT-proxy tier
# ---------------------------------------------------------------------------

def wbgt_proxy_tier(wbgt_celsius: float) -> str:
    """
    Classify the estimated WBGT proxy.

    These thresholds are deliberately treated as WaveWarn's
    heat-stress proxy thresholds, not as official occupational
    exposure limits.
    """

    wbgt = float(wbgt_celsius)

    if wbgt >= 32.0:
        return "extreme"

    if wbgt >= 29.0:
        return "high"

    if wbgt >= 26.0:
        return "moderate"

    if wbgt >= 23.0:
        return "caution"

    return "safe"


# ---------------------------------------------------------------------------
# Night recovery
# ---------------------------------------------------------------------------

def nighttime_recovery_score(
    daily_max_temperature_c: float | None,
    nighttime_min_temperature_c: float | None,
) -> float:
    """
    Estimate overnight recovery quality.

    A larger day/night temperature drop generally means more opportunity
    for cooling. A smaller drop indicates poorer overnight recovery.

    Returns:
        0-100 recovery score.

        100 = strong recovery
        0   = very poor recovery
    """

    if (
        daily_max_temperature_c is None
        or nighttime_min_temperature_c is None
    ):
        return 50.0

    day_max = float(daily_max_temperature_c)
    night_min = float(nighttime_min_temperature_c)

    recovery_gap = day_max - night_min

    # A 15°C or greater overnight drop is treated as strong recovery.
    # A 3°C or smaller drop is treated as very poor recovery.
    score = ((recovery_gap - 3.0) / 12.0) * 100.0

    score = max(0.0, min(100.0, score))

    return round(score, 2)


def nighttime_recovery_tier(
    recovery_score: float,
) -> str:
    """
    Convert recovery score into a qualitative recovery tier.
    """

    score = float(recovery_score)

    if score >= 75.0:
        return "good"

    if score >= 50.0:
        return "fair"

    if score >= 25.0:
        return "poor"

    return "very_poor"


# ---------------------------------------------------------------------------
# Solar and wind modifiers
# ---------------------------------------------------------------------------

def solar_load_level(
    solar_radiation_wm2: float | None,
) -> str:
    """
    Describe daytime solar loading.
    """

    if solar_radiation_wm2 is None:
        return "unknown"

    solar = max(0.0, float(solar_radiation_wm2))

    if solar >= 700.0:
        return "strong"

    if solar >= 400.0:
        return "moderate"

    return "low"


def wind_cooling_level(
    wind_speed_kmh: float | None,
) -> str:
    """
    Describe potential convective cooling from wind.
    """

    if wind_speed_kmh is None:
        return "unknown"

    wind = max(0.0, float(wind_speed_kmh))

    if wind < 5.0:
        return "weak"

    if wind < 15.0:
        return "moderate"

    return "strong"


# ---------------------------------------------------------------------------
# Combined hourly metrics
# ---------------------------------------------------------------------------

@dataclass
class HourlyHeatMetrics:
    temperature_c: float
    relative_humidity_percent: float
    wind_speed_kmh: float | None
    solar_radiation_wm2: float | None

    heat_index_c: float
    apparent_temperature_c: float
    wbgt_proxy_c: float

    heat_index_tier: str
    wbgt_proxy_tier: str

    solar_load: str
    wind_cooling: str

    @property
    def primary_tier(self) -> str:
        """
        Select the stronger of the main heat-stress indicators.
        """

        hi_order = TIER_ORDER[self.heat_index_tier]
        wbgt_order = TIER_ORDER[self.wbgt_proxy_tier]

        if wbgt_order > hi_order:
            return self.wbgt_proxy_tier

        return self.heat_index_tier


def calculate_hourly_heat_metrics(
    *,
    temperature_c: float,
    relative_humidity_percent: float,
    wind_speed_kmh: float | None = None,
    solar_radiation_wm2: float | None = None,
) -> HourlyHeatMetrics:
    """
    Calculate all heatwave-specific metrics for one hour.
    """

    hi = heat_index_c(
        temperature_c,
        relative_humidity_percent,
    )

    apparent = apparent_temperature_c(
        temperature_c,
        relative_humidity_percent,
        wind_speed_kmh,
    )

    wbgt = wbgt_proxy_c(
        temperature_c,
        relative_humidity_percent,
        wind_speed_kmh,
        solar_radiation_wm2,
    )

    return HourlyHeatMetrics(
        temperature_c=float(temperature_c),
        relative_humidity_percent=float(
            relative_humidity_percent
        ),
        wind_speed_kmh=(
            None
            if wind_speed_kmh is None
            else float(wind_speed_kmh)
        ),
        solar_radiation_wm2=(
            None
            if solar_radiation_wm2 is None
            else float(solar_radiation_wm2)
        ),
        heat_index_c=hi,
        apparent_temperature_c=apparent,
        wbgt_proxy_c=wbgt,
        heat_index_tier=heat_index_tier(hi),
        wbgt_proxy_tier=wbgt_proxy_tier(wbgt),
        solar_load=solar_load_level(
            solar_radiation_wm2
        ),
        wind_cooling=wind_cooling_level(
            wind_speed_kmh
        ),
    )


# ---------------------------------------------------------------------------
# Daily heatwave qualification
# ---------------------------------------------------------------------------

@dataclass
class DailyHeatMetrics:
    date: str

    max_temperature_c: Optional[float]
    min_temperature_c: Optional[float]

    max_heat_index_c: Optional[float]
    max_wbgt_proxy_c: Optional[float]

    min_night_heat_index_c: Optional[float]
    min_night_temperature_c: Optional[float]

    average_heat_index_c: Optional[float]
    average_wbgt_proxy_c: Optional[float]

    daytime_peak_tier: str
    nighttime_recovery_score: float
    nighttime_recovery_tier: str

    heatwave_candidate: bool


def daily_heatwave_candidate(
    *,
    max_heat_index_celsius: float | None,
    max_wbgt_proxy_celsius: float | None,
    min_night_heat_index_celsius: float | None,
    min_night_temperature_celsius: float | None,
) -> bool:
    """
    Determine whether a day is a heatwave candidate.

    This intentionally does NOT declare a heatwave by itself.

    A day is a candidate when there is substantial daytime heat stress
    AND there is evidence of insufficient overnight recovery.

    The final heatwave decision is made by the persistence layer.
    """

    if (
        max_heat_index_celsius is None
        and max_wbgt_proxy_celsius is None
    ):
        return False

    daytime_hot = (
        (
            max_heat_index_celsius is not None
            and max_heat_index_celsius >= 40.6
        )
        or (
            max_wbgt_proxy_celsius is not None
            and max_wbgt_proxy_celsius >= 28.0
        )
    )

    if not daytime_hot:
        return False

    poor_night_recovery = (
        (
            min_night_heat_index_celsius is not None
            and min_night_heat_index_celsius >= 30.0
        )
        or (
            min_night_temperature_celsius is not None
            and min_night_temperature_celsius >= 27.0
        )
    )

    return bool(poor_night_recovery)


# ---------------------------------------------------------------------------
# Persistence
# ---------------------------------------------------------------------------

def find_heatwave_spells(
    daily_metrics: list[DailyHeatMetrics],
    *,
    minimum_days: int = 3,
) -> list[dict]:
    """
    Find consecutive heatwave-candidate periods.

    The persistence rule is deliberately separate from the hourly
    heat-stress calculations.
    """

    if minimum_days < 2:
        raise ValueError("minimum_days must be at least 2")

    spells: list[list[DailyHeatMetrics]] = []
    current: list[DailyHeatMetrics] = []

    for day in daily_metrics:
        if day.heatwave_candidate:
            current.append(day)
        else:
            if len(current) >= minimum_days:
                spells.append(current)
            current = []

    if len(current) >= minimum_days:
        spells.append(current)

    output = []

    for spell in spells:
        peak = max(
            spell,
            key=lambda d: (
                TIER_ORDER.get(d.daytime_peak_tier, 0),
                d.max_heat_index_c
                if d.max_heat_index_c is not None
                else -999.0,
                d.max_wbgt_proxy_c
                if d.max_wbgt_proxy_c is not None
                else -999.0,
            ),
        )

        output.append(
            {
                "start": spell[0].date,
                "end": spell[-1].date,
                "days": len(spell),
                "peak": {
                    "date": peak.date,
                    "tier": peak.daytime_peak_tier,
                    "max_heat_index_c": peak.max_heat_index_c,
                    "max_wbgt_proxy_c": peak.max_wbgt_proxy_c,
                },
            }
        )

    return output