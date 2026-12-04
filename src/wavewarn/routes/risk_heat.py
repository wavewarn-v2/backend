from fastapi import APIRouter, Query, HTTPException
from typing import Dict, Any, List, Optional

from ..utils.weather_provider import (
    get_weather_hourly,
    WeatherProviderError,
)

from ..utils.heat_math import (
    heat_index_c,
    wbgt_shade_c,
    tier_from_heat,
)


router = APIRouter(
    prefix="/risk",
    tags=["risk"],
)


def _iso_date(ts: str) -> str:
    return ts.split("T")[0] if "T" in ts else ts[:10]


def _round_or_none(
    value: Optional[float],
    digits: int = 1,
) -> Optional[float]:
    if value is None:
        return None

    return round(float(value), digits)


# ---------------------------------------------------------------------------
# Hourly heat risk
# ---------------------------------------------------------------------------

@router.get("/heat/hourly")
def heat_hourly(
    lat: float = Query(...),
    lon: float = Query(...),
    provider: Optional[str] = Query(
        None,
        description="openmeteo | openweather | auto (default: server setting)",
    ),
    days: int = Query(
        10,
        ge=1,
        le=10,
    ),
) -> Dict[str, Any]:

    try:
        wx = get_weather_hourly(
            lat,
            lon,
            provider=provider,
            days=days,
        )

        hourly = wx.get("hourly", {}) or {}

        times: List[str] = (
            hourly.get("time", []) or []
        )

        temperatures: List[Optional[float]] = (
            hourly.get("temperature_2m", []) or []
        )

        humidity: List[Optional[float]] = (
            hourly.get("relative_humidity_2m", []) or []
        )

        wind_speed: List[Optional[float]] = (
            hourly.get("wind_speed_10m", []) or []
        )

        solar_radiation: List[Optional[float]] = (
            hourly.get("shortwave_radiation", []) or []
        )

        uv_index: List[Optional[float]] = (
            hourly.get("uv_index", []) or []
        )

        apparent_temperature: List[Optional[float]] = (
            hourly.get("apparent_temperature", []) or []
        )

        # Keep all arrays aligned.
        n = min(
            len(times),
            len(temperatures),
            len(humidity),
        )

        timeline: List[Dict[str, Any]] = []

        for i in range(n):
            ts = times[i]

            temp = temperatures[i]
            rh = humidity[i]

            if temp is None or rh is None:
                continue

            hi = heat_index_c(
                temp,
                rh,
            )

            wbgt = wbgt_shade_c(
                temp,
                rh,
            )

            tier = tier_from_heat(
                hi,
                wbgt,
            )

            row: Dict[str, Any] = {
                "ts": ts,
                "t_c": _round_or_none(temp),
                "rh_pct": _round_or_none(rh),
                "hi_c": _round_or_none(hi),
                "wbgt_c": _round_or_none(wbgt),
                "tier": tier,
            }

            # These are environmental drivers.
            # They are returned as data for future adaptation/risk
            # interpretation. They are NOT being falsely inserted into
            # the current shade-WBGT calculation.
            if i < len(wind_speed):
                row["wind_speed_10m"] = _round_or_none(
                    wind_speed[i]
                )

            if i < len(solar_radiation):
                row["shortwave_radiation"] = _round_or_none(
                    solar_radiation[i]
                )

            if i < len(uv_index):
                row["uv_index"] = _round_or_none(
                    uv_index[i]
                )

            if i < len(apparent_temperature):
                row["apparent_temperature_c"] = _round_or_none(
                    apparent_temperature[i]
                )

            timeline.append(row)

        return {
            "ok": True,
            "provider": wx.get("provider"),
            "hours": len(timeline),
            "timeline": timeline,
        }

    except WeatherProviderError as e:
        raise HTTPException(
            status_code=400,
            detail=str(e),
        )

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Heat hourly failed: {e}",
        )


# ---------------------------------------------------------------------------
# Daily heat risk
# ---------------------------------------------------------------------------

@router.get("/heat/daily")
def heat_daily(
    lat: float = Query(...),
    lon: float = Query(...),
    provider: Optional[str] = Query(
        None,
        description="openmeteo | openweather | auto (default: server setting)",
    ),
    days: int = Query(
        10,
        ge=1,
        le=10,
    ),
) -> Dict[str, Any]:

    try:
        wx = get_weather_hourly(
            lat,
            lon,
            provider=provider,
            days=days,
        )

        hourly = wx.get("hourly", {}) or {}

        times = hourly.get(
            "time",
            [],
        ) or []

        temperatures = hourly.get(
            "temperature_2m",
            [],
        ) or []

        humidity = hourly.get(
            "relative_humidity_2m",
            [],
        ) or []

        wind_speed = hourly.get(
            "wind_speed_10m",
            [],
        ) or []

        solar_radiation = hourly.get(
            "shortwave_radiation",
            [],
        ) or []

        uv_index = hourly.get(
            "uv_index",
            [],
        ) or []

        n = min(
            len(times),
            len(temperatures),
            len(humidity),
        )

        by_day: Dict[
            str,
            List[Dict[str, Any]],
        ] = {}

        for i in range(n):
            ts = times[i]

            temp = temperatures[i]
            rh = humidity[i]

            if temp is None or rh is None:
                continue

            hi = heat_index_c(
                temp,
                rh,
            )

            wbgt = wbgt_shade_c(
                temp,
                rh,
            )

            if hi is None and wbgt is None:
                continue

            date = _iso_date(ts)

            row: Dict[str, Any] = {
                "t": temp,
                "hi": hi,
                "wb": wbgt,
            }

            if i < len(wind_speed):
                row["wind"] = wind_speed[i]

            if i < len(solar_radiation):
                row["solar"] = solar_radiation[i]

            if i < len(uv_index):
                row["uv"] = uv_index[i]

            by_day.setdefault(
                date,
                [],
            ).append(row)

        days_out: List[Dict[str, Any]] = []

        for date in sorted(by_day.keys()):
            hours_for_day = by_day[date]

            valid_t = [
                h["t"]
                for h in hours_for_day
                if h["t"] is not None
            ]

            valid_hi = [
                h["hi"]
                for h in hours_for_day
                if h["hi"] is not None
            ]

            valid_wb = [
                h["wb"]
                for h in hours_for_day
                if h["wb"] is not None
            ]

            valid_wind = [
                h["wind"]
                for h in hours_for_day
                if h.get("wind") is not None
            ]

            valid_solar = [
                h["solar"]
                for h in hours_for_day
                if h.get("solar") is not None
            ]

            valid_uv = [
                h["uv"]
                for h in hours_for_day
                if h.get("uv") is not None
            ]

            t_min = (
                min(valid_t)
                if valid_t
                else None
            )

            hi_max = (
                max(valid_hi)
                if valid_hi
                else None
            )

            wbgt_max = (
                max(valid_wb)
                if valid_wb
                else None
            )

            wind_max = (
                max(valid_wind)
                if valid_wind
                else None
            )

            solar_max = (
                max(valid_solar)
                if valid_solar
                else None
            )

            uv_max = (
                max(valid_uv)
                if valid_uv
                else None
            )

            tier = tier_from_heat(
                hi_max,
                wbgt_max,
            )

            days_out.append(
                {
                    "date": date,
                    "t_min_c": _round_or_none(
                        t_min
                    ),
                    "hi_max_c": _round_or_none(
                        hi_max
                    ),
                    "wbgt_max_c": _round_or_none(
                        wbgt_max
                    ),
                    "wind_max_10m": _round_or_none(
                        wind_max
                    ),
                    "shortwave_radiation_max": _round_or_none(
                        solar_max
                    ),
                    "uv_max": _round_or_none(
                        uv_max
                    ),
                    "tier": tier,
                }
            )

        return {
            "ok": True,
            "provider": wx.get("provider"),
            "days": days_out,
        }

    except WeatherProviderError as e:
        raise HTTPException(
            status_code=400,
            detail=str(e),
        )

    except Exception as e:
        raise HTTPException(
            status_code=502,
            detail=f"Heat daily failed: {e}",
        )