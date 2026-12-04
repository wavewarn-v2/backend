from typing import Dict, Any, Optional

from .openmeteo_weather_client import (
    fetch_weather_hourly as om_fetch,
    OMWeatherError,
)

from .openweather_client import (
    fetch_hourly as owm_fetch,
    OWMError,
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

    "auto" tries Open-Meteo first and falls back to OpenWeather. When the
    fallback is used the result says so (fallback_from / fallback_reason) and
    may cover a shorter horizon (OpenWeather is ~48 h and has no solar data).
    """

    selected = (
        prefer or provider or CFG.weather_provider_prefer or "auto"
    ).strip().lower()

    try:

        if selected == "openmeteo":
            return {"provider": "openmeteo", **om_fetch(lat, lon, days=days)}

        if selected == "openweather":
            return {"provider": "openweather", **owm_fetch(lat, lon, days=days, hours=hours)}

        if selected == "auto":
            try:
                return {"provider": "openmeteo", **om_fetch(lat, lon, days=days)}
            except Exception as primary_error:
                try:
                    return {
                        "provider": "openweather",
                        "fallback_from": "openmeteo",
                        "fallback_reason": f"{type(primary_error).__name__}: {primary_error}",
                        **owm_fetch(lat, lon, days=days, hours=hours),
                    }
                except Exception as secondary_error:
                    raise WeatherProviderError(
                        f"All weather providers failed. "
                        f"openmeteo: {primary_error}; openweather: {secondary_error}"
                    ) from secondary_error

        raise WeatherProviderError(f"Unknown weather provider: {selected}")

    except (OMWeatherError, OWMError) as e:
        raise WeatherProviderError(str(e)) from e


# Backwards compatibility
get_hourly_weather = get_weather_hourly
