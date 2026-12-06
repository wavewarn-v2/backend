#src/wavewarn/utils/openweather_client.py
import os
import requests

from typing import Dict, Any, List, Optional

from .weather_codes import wmo_from_owm

from datetime import datetime, timezone


class OWMError(Exception):
    pass


def _get_api_key() -> str:
    api = (
        os.getenv("OWM_API_KEY")
        or os.getenv("OPENWEATHER_API_KEY")
    )

    if not api:
        raise OWMError(
            "Missing OWM_API_KEY in environment (.env)."
        )

    return api


def _iso_utc_from_unix(ts: int, offset_seconds: int = 0) -> str:
    # OpenWeather returns UNIX seconds (UTC). offset_seconds shifts the value to
    # the location's LOCAL time so it matches Open-Meteo's timezone=auto output.
    return datetime.fromtimestamp(
        int(ts) + int(offset_seconds),
        tz=timezone.utc,
    ).strftime("%Y-%m-%dT%H:%M")


def fetch_onecall(
    lat: float,
    lon: float,
    *,
    units: str = "metric",
    exclude: str = "minutely,alerts",
) -> Dict[str, Any]:
    """
    Calls OpenWeather One Call 3.0 API.

    Returns the raw JSON response.
    """

    api = _get_api_key()

    url = "https://api.openweathermap.org/data/3.0/onecall"

    params = {
        "lat": lat,
        "lon": lon,
        "appid": api,
        "units": units,
        "exclude": exclude,
    }

    try:
        r = requests.get(
            url,
            params=params,
            timeout=15,
        )

        if r.status_code == 401:
            raise OWMError(
                "OpenWeather: 401 Unauthorized "
                "(check API key & plan)."
            )

        if r.status_code == 429:
            raise OWMError(
                "OpenWeather: 429 Rate limit exceeded."
            )

        r.raise_for_status()

        return r.json()

    except requests.RequestException as e:
        raise OWMError(
            f"OpenWeather request failed: {e}"
        ) from e


def normalize_to_openmeteo_shape(
    onecall: Dict[str, Any],
) -> Dict[str, Any]:
    """
    Convert OpenWeather hourly data into the
    standardized WaveWarn hourly weather shape.

    Standardized fields:

    time
    temperature_2m
    relative_humidity_2m
    wind_speed_10m
    apparent_temperature
    uv_index
    shortwave_radiation
    cloud_cover

    Fields that are not available from the current
    OpenWeather response are returned as None.

    No weather values are fabricated.
    """

    hourly = onecall.get("hourly", []) or []
    offset_seconds = int(onecall.get("timezone_offset", 0) or 0)

    out_time: List[str] = []

    out_t2m: List[Optional[float]] = []
    out_rh: List[Optional[float]] = []
    out_ws: List[Optional[float]] = []

    out_apparent: List[Optional[float]] = []
    out_uv: List[Optional[float]] = []

    out_radiation: List[Optional[float]] = []
    out_cloud: List[Optional[float]] = []
    out_pop: List[Optional[float]] = []
    out_code: List[Optional[int]] = []

    for h in hourly:
        dt = h.get("dt")

        if dt is not None:
            out_time.append(
                _iso_utc_from_unix(dt, offset_seconds)
            )
        else:
            out_time.append("")

        # Direct OpenWeather mappings
        out_t2m.append(h.get("temp"))
        out_rh.append(h.get("humidity"))
        wind_ms = h.get("wind_speed")
        out_ws.append(
            None if wind_ms is None else round(float(wind_ms) * 3.6, 2)
        )

        # OpenWeather apparent temperature
        out_apparent.append(
            h.get("feels_like")
        )

        # One Call 3.0 hourly has a UV index ("uvi") but no
        # radiation value.
        out_uv.append(h.get("uvi"))
        out_radiation.append(None)

        # Chance of rain: OpenWeather gives 0-1, we use percent.
        pop = h.get("pop")
        out_pop.append(None if pop is None else round(float(pop) * 100))

        # Weather type, mapped to the nearest WMO code.
        wx = (h.get("weather") or [{}])[0] or {}
        out_code.append(wmo_from_owm(wx.get("id")))

        # OpenWeather cloud cover is expressed as
        # cloudiness percentage.
        out_cloud.append(
            h.get("clouds")
        )

    return {
        "utc_offset_seconds": offset_seconds,
        "hourly": {
            "time": out_time,

            "temperature_2m": out_t2m,

            "relative_humidity_2m": out_rh,

            "wind_speed_10m": out_ws,

            "apparent_temperature": out_apparent,

            "uv_index": out_uv,

            "shortwave_radiation": out_radiation,

            "cloud_cover": out_cloud,

            "precipitation_probability": out_pop,

            "weather_code": out_code,
        }
    }


def fetch_hourly(
    lat: float,
    lon: float,
    *,
    days: int = 2,
    hours: Optional[int] = None,
) -> Dict[str, Any]:
    """
    Convenience wrapper.

    OpenWeather One Call provides the hourly horizon
    available under the configured API plan.

    If hours is provided, it takes precedence.

    Returns normalized WaveWarn hourly weather data.
    """

    raw = fetch_onecall(lat, lon)

    norm = normalize_to_openmeteo_shape(raw)

    available_hours = len(
        norm["hourly"]["time"]
    )

    if hours is None:
        hours = min(
            available_hours,
            int(days) * 24,
        )
    else:
        hours = min(
            available_hours,
            int(hours),
        )

    for key in [
        "time",
        "temperature_2m",
        "relative_humidity_2m",
        "wind_speed_10m",
        "apparent_temperature",
        "uv_index",
        "shortwave_radiation",
        "cloud_cover",
        "precipitation_probability",
        "weather_code",
    ]:
        norm["hourly"][key] = (
            norm["hourly"][key][:hours]
        )

    return norm