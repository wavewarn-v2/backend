# src/wavewarn/utils/aqi.py
# AQI computation for PM2.5 (µg/m3) and O3 (ppb) using US EPA breakpoints.
#
# NOTE (decision pending): this is the US EPA scale with the PM2.5 breakpoints
# in force BEFORE the 2024 revision. For an India-focused app the CPCB NAQI may
# be the better standard. Keep one clearly named standard per endpoint.

import math
from typing import Optional

AQI_STANDARD = "US EPA (PM2.5 breakpoints before the 2024 revision)"

# PM2.5 breakpoints (µg/m3), truncated to 0.1 per EPA practice
_PM25_BP = [
    (0.0, 12.0, 0, 50),
    (12.1, 35.4, 51, 100),
    (35.5, 55.4, 101, 150),
    (55.5, 150.4, 151, 200),
    (150.5, 250.4, 201, 300),
    (250.5, 350.4, 301, 400),
    (350.5, 500.4, 401, 500),
]

# O3 (8-hr) breakpoints (ppb), truncated to integer. Hourly values are only a rough proxy.
_O3_BP = [
    (0, 54, 0, 50),
    (55, 70, 51, 100),
    (71, 85, 101, 150),
    (86, 105, 151, 200),
    (106, 200, 201, 300),  # coarse upper bucket
]


def _interp_aqi(c: float, bp, decimals: int):
    """
    Linear interpolation inside a breakpoint table.

    BUG FIXED: values that fell between two table rows (e.g. PM2.5 = 12.05) or
    above the last row returned None. The value is now truncated to the table's
    precision (so 12.05 -> 12.0) and values above the table clamp to its top AQI.
    """
    if c is None or not math.isfinite(c):
        return None

    c = max(0.0, c)
    factor = 10 ** decimals
    c = math.floor(c * factor) / factor

    for lo, hi, aqi_lo, aqi_hi in bp:
        if lo <= c <= hi:
            return round((aqi_hi - aqi_lo) * (c - lo) / (hi - lo) + aqi_lo)

    if c > bp[-1][1]:
        return bp[-1][3]
    return None


def aqi_pm25(ugm3: Optional[float]) -> Optional[int]:
    if ugm3 is None:
        return None
    return _interp_aqi(float(ugm3), _PM25_BP, decimals=1)


def aqi_o3(ppb: Optional[float]) -> Optional[int]:
    if ppb is None:
        return None
    return _interp_aqi(float(ppb), _O3_BP, decimals=0)


# PM10 (24-hour, ug/m3) and NO2 (1-hour, ppb). WaveWarn feeds daily means, so
# NO2 reads lower than a true peak-hour index would.
_PM10_BP = [
    (0, 54, 0, 50),
    (55, 154, 51, 100),
    (155, 254, 101, 150),
    (255, 354, 151, 200),
    (355, 424, 201, 300),
    (425, 504, 301, 400),
    (505, 604, 401, 500),
]

_NO2_BP = [
    (0, 53, 0, 50),
    (54, 100, 51, 100),
    (101, 360, 101, 150),
    (361, 649, 151, 200),
    (650, 1249, 201, 300),
    (1250, 1649, 301, 400),
    (1650, 2049, 401, 500),
]

NO2_UGM3_PER_PPB = 1.88  # at 25 C and 1 atm


def aqi_pm10(ugm3: Optional[float]) -> Optional[int]:
    if ugm3 is None:
        return None
    return _interp_aqi(float(ugm3), _PM10_BP, decimals=0)


def aqi_no2(ppb: Optional[float]) -> Optional[int]:
    if ppb is None:
        return None
    return _interp_aqi(float(ppb), _NO2_BP, decimals=0)


def aqi_overall(pm25_ugm3: Optional[float], o3_ppb: Optional[float]) -> Optional[int]:
    a_pm = aqi_pm25(pm25_ugm3)
    a_o3 = aqi_o3(o3_ppb)
    vals = [v for v in (a_pm, a_o3) if v is not None]
    return max(vals) if vals else None


def aqi_tier(aqi: Optional[int]) -> str:
    if aqi is None: return "unknown"
    if aqi <= 50: return "good"
    if aqi <= 100: return "moderate"
    if aqi <= 150: return "unhealthy_for_sensitive"
    if aqi <= 200: return "unhealthy"
    if aqi <= 300: return "very_unhealthy"
    return "hazardous"


# ---------------------------------------------------------------------------
# India: CPCB National Air Quality Index (NAQI)
# ---------------------------------------------------------------------------
# Sub-index breakpoints (CPCB, 2014). PM2.5 is a 24-hour average in ug/m3,
# O3 an 8-hour average in ug/m3. WaveWarn uses daily means of hourly
# forecasts, so values are an approximation of the official index.
# The CPCB tables end the "Severe" band open-ended; WaveWarn closes it at the
# values below and clamps above them to 500.

STANDARD_US_EPA = "us_epa"
STANDARD_NAQI = "naqi"
STANDARDS = (STANDARD_US_EPA, STANDARD_NAQI)

NAQI_STANDARD = "India CPCB National Air Quality Index (approximate)"

_NAQI_PM25_BP = [
    (0, 30, 0, 50),
    (31, 60, 51, 100),
    (61, 90, 101, 200),
    (91, 120, 201, 300),
    (121, 250, 301, 400),
    (251, 380, 401, 500),
]

_NAQI_O3_BP = [
    (0, 50, 0, 50),
    (51, 100, 51, 100),
    (101, 168, 101, 200),
    (169, 208, 201, 300),
    (209, 748, 301, 400),
    (749, 1000, 401, 500),
]


def _interp_naqi(c: Optional[float], bp) -> Optional[int]:
    """CPCB tables use whole numbers; values between rows round to the row."""
    if c is None or not math.isfinite(c):
        return None
    c = max(0.0, float(c))
    ci = round(c)
    for lo, hi, a_lo, a_hi in bp:
        if lo <= ci <= hi:
            return round(a_lo + (a_hi - a_lo) * (ci - lo) / (hi - lo))
    if ci > bp[-1][1]:
        return bp[-1][3]
    return None


# PM10 and NO2 are 24-hour averages in ug/m3.
_NAQI_PM10_BP = [
    (0, 50, 0, 50),
    (51, 100, 51, 100),
    (101, 250, 101, 200),
    (251, 350, 201, 300),
    (351, 430, 301, 400),
    (431, 510, 401, 500),
]

_NAQI_NO2_BP = [
    (0, 40, 0, 50),
    (41, 80, 51, 100),
    (81, 180, 101, 200),
    (181, 280, 201, 300),
    (281, 400, 301, 400),
    (401, 500, 401, 500),
]


def naqi_pm10(ugm3: Optional[float]) -> Optional[int]:
    return _interp_naqi(ugm3, _NAQI_PM10_BP)


def naqi_no2(ugm3: Optional[float]) -> Optional[int]:
    return _interp_naqi(ugm3, _NAQI_NO2_BP)


def naqi_pm25(ugm3: Optional[float]) -> Optional[int]:
    return _interp_naqi(ugm3, _NAQI_PM25_BP)


def naqi_o3(ugm3: Optional[float]) -> Optional[int]:
    return _interp_naqi(ugm3, _NAQI_O3_BP)


def naqi_category(aqi: Optional[int]) -> str:
    if aqi is None:
        return "unknown"
    if aqi <= 50:
        return "good"
    if aqi <= 100:
        return "satisfactory"
    if aqi <= 200:
        return "moderate"
    if aqi <= 300:
        return "poor"
    if aqi <= 400:
        return "very_poor"
    return "severe"


def _dominant(components: dict) -> Optional[str]:
    vals = {k: v for k, v in components.items() if v is not None}
    return max(vals, key=vals.get) if vals else None


def compute_aqi(
    pm25_ugm3: Optional[float],
    o3_ppb: Optional[float],
    standard: str = STANDARD_US_EPA,
    *,
    pm10_ugm3: Optional[float] = None,
    no2_ugm3: Optional[float] = None,
) -> dict:
    """
    AQI in the requested standard, from PM2.5, O3 and (when given) PM10 and NO2.
    The overall index is the highest pollutant sub-index, as both standards do;
    "dominant" names that pollutant.

    Always returns the US EPA tier as "tier" (the vocabulary the combined-risk
    code understands) and the standard's own category as "category".
    """
    no2_ppb = None if no2_ugm3 is None else float(no2_ugm3) / NO2_UGM3_PER_PPB
    epa_parts = {
        "pm25": aqi_pm25(pm25_ugm3),
        "pm10": aqi_pm10(pm10_ugm3),
        "o3": aqi_o3(o3_ppb),
        "no2": aqi_no2(no2_ppb),
    }
    epa_vals = [v for v in epa_parts.values() if v is not None]
    epa = max(epa_vals) if epa_vals else None
    epa_tier = aqi_tier(epa)
    o3_ugm3 = None if o3_ppb is None else float(o3_ppb) * 2.0
    if standard == STANDARD_NAQI:
        # Open-Meteo ozone arrives in ug/m3 and is halved to ppb upstream;
        # double it back for NAQI, which uses ug/m3.
        parts = {
            "pm25": naqi_pm25(pm25_ugm3),
            "pm10": naqi_pm10(pm10_ugm3),
            "o3": naqi_o3(o3_ugm3),
            "no2": naqi_no2(no2_ugm3),
        }
        vals = [v for v in parts.values() if v is not None]
        overall = max(vals) if vals else None
        return {
            "aqi": overall,
            "category": naqi_category(overall),
            "tier": epa_tier,
            "standard": STANDARD_NAQI,
            "standard_name": NAQI_STANDARD,
            "components": parts,
            "dominant": _dominant(parts),
            "o3_ugm3": o3_ugm3,
        }
    return {
        "aqi": epa,
        "category": epa_tier,
        "tier": epa_tier,
        "standard": STANDARD_US_EPA,
        "standard_name": AQI_STANDARD,
        "components": epa_parts,
        "dominant": _dominant(epa_parts),
        "o3_ugm3": o3_ugm3,
    }
