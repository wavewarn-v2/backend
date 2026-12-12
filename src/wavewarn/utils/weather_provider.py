from typing import Dict, Any, Optional

from .openmeteo_weather_client import (
    fetch_weather_hourly as om_fetch,
    OMWeatherError,
)

from .openweather_client import (
    fetch_hourly as owm_fetch,
    OWMError,
)

from .metno_weather_client import (
    fetch_weather_hourly as metno_fetch,
    METNoError,
)

from .settings import CFG


class WeatherProviderError(Exception):
    pass


def get_weather_hourly(
    lat: float,
    lon: float,
    *,
    provider: Optional[str] = None,
    days: int = 5,
    hours: int | None = None,
    prefer: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Hourly weather from the configured provider.

    Provider choice (first one that is set wins):
        prefer  ->  provider  ->  server setting (WEATHER_PROVIDER_PREFER / admin config)  ->  "auto"

    "auto" tries Open-Meteo first, then MET Norway (free, ~10 days), then
    OpenWeather. When a fallback is used the result says so (fallback_from /
    fallback_reason). OpenWeather covers a shorter horizon (~48 h) and neither
    fallback has solar radiation.
    """

    selected = (
        prefer or provider or CFG.weather_provider_prefer or "auto"
    ).strip().lower()

    try:

        if selected == "openmeteo":
            return {"provider": "openmeteo", **om_fetch(lat, lon, days=days)}

        if selected == "metno":
            return {"provider": "metno", **metno_fetch(lat, lon, days=days)}

        if selected == "openweather":
            return {"provider": "openweather", **owm_fetch(lat, lon, days=days, hours=hours)}

        if selected == "auto":
            try:
                return {"provider": "openmeteo", **om_fetch(lat, lon, days=days)}
            except Exception as primary_error:
                reason = f"{type(primary_error).__name__}: {primary_error}"
                try:
                    return {
                        "provider": "metno",
                        "fallback_from": "openmeteo",
                        "fallback_reason": reason,
                        **metno_fetch(lat, lon, days=days),
                    }
                except Exception as metno_error:
                    reason += f"; {type(metno_error).__name__}: {metno_error}"
                try:
                    return {
                        "provider": "openweather",
                        "fallback_from": "openmeteo",
                        "fallback_reason": reason,
                        **owm_fetch(lat, lon, days=days, hours=hours),
                    }
                except Exception as secondary_error:
                    raise WeatherProviderError(
                        f"All weather providers failed. "
                        f"{reason}; openweather: {secondary_error}"
                    ) from secondary_error

        raise WeatherProviderError(f"Unknown weather provider: {selected}")

    except (OMWeatherError, METNoError, OWMError) as e:
        raise WeatherProviderError(str(e)) from e


# Backwards compatibility
get_hourly_weather = get_weather_hourly
