# src/wavewarn/utils/risk_engine.py

from typing import Any, Dict, List, Optional

from .heat_math import (
    heat_index_c,
    wbgt_shade_c,
    tier_from_heat,
)


# Risk severity ordering used throughout WaveWarn.
RISK_ORDER = {
    "unknown": 0,
    "safe": 1,
    "caution": 2,
    "risk": 3,
    "extreme": 4,
}


def _worse_risk(a: str, b: str) -> str:
    """
    Return the more severe of two WaveWarn risk tiers.
    """
    return a if RISK_ORDER.get(a, 0) >= RISK_ORDER.get(b, 0) else b


def calculate_hourly_risk(
    temperature_c: Optional[float],
    relative_humidity_pct: Optional[float],
) -> Dict[str, Any]:
    """
    Calculate the WaveWarn heat risk for one forecast hour.

    Weather inputs come from the external weather provider.
    Heat metrics and risk classification are calculated by WaveWarn.

    Returns:
        {
            "risk": "...",
            "heat_index_c": ...,
            "wbgt_c": ...,
            "reasons": [...]
        }
    """

    if temperature_c is None or relative_humidity_pct is None:
        return {
            "risk": "unknown",
            "heat_index_c": None,
            "wbgt_c": None,
            "reasons": ["missing_weather_data"],
        }

    hi = heat_index_c(
        float(temperature_c),
        float(relative_humidity_pct),
    )

    wbgt = wbgt_shade_c(
        float(temperature_c),
        float(relative_humidity_pct),
    )

    risk = tier_from_heat(hi, wbgt)

    reasons: List[str] = []

    # Explain which heat indicators contributed to the result.
    if hi is not None:
        if hi >= 41.0:
            reasons.append("extreme_heat_index")
        elif hi >= 33.0:
            reasons.append("high_heat_index")
        elif hi >= 27.0:
            reasons.append("elevated_heat_index")

    if wbgt is not None:
        if wbgt >= 30.5:
            reasons.append("extreme_wbgt")
        elif wbgt >= 28.0:
            reasons.append("high_wbgt")
        elif wbgt >= 25.0:
            reasons.append("elevated_wbgt")

    return {
        "risk": risk,
        "heat_index_c": round(hi, 1) if hi is not None else None,
        "wbgt_c": round(wbgt, 1) if wbgt is not None else None,
        "reasons": reasons,
    }


def calculate_daily_risk(
    hourly_results: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Summarize a day's hourly WaveWarn risk results.

    The daily risk is the worst hourly risk during the day.

    Also reports:
      - peak heat index
      - peak WBGT
      - number of elevated hours
      - peak risk
    """

    if not hourly_results:
        return {
            "risk": "unknown",
            "peak_risk": "unknown",
            "heat_index_max_c": None,
            "wbgt_max_c": None,
            "elevated_hours": 0,
        }

    peak_risk = "unknown"
    hi_values: List[float] = []
    wbgt_values: List[float] = []

    elevated_hours = 0

    for hour in hourly_results:
        risk = hour.get("risk", "unknown")

        peak_risk = _worse_risk(
            peak_risk,
            risk,
        )

        hi = hour.get("heat_index_c")
        wbgt = hour.get("wbgt_c")

        if hi is not None:
            hi_values.append(float(hi))

        if wbgt is not None:
            wbgt_values.append(float(wbgt))

        if RISK_ORDER.get(risk, 0) >= RISK_ORDER["caution"]:
            elevated_hours += 1

    return {
        "risk": peak_risk,
        "peak_risk": peak_risk,
        "heat_index_max_c": (
            round(max(hi_values), 1)
            if hi_values
            else None
        ),
        "wbgt_max_c": (
            round(max(wbgt_values), 1)
            if wbgt_values
            else None
        ),
        "elevated_hours": elevated_hours,
    }