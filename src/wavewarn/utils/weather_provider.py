from typing import Dict, Any, Optional

from .openmeteo_weather_client import (
    fetch_weather_hourly as om_fetch,
    OMWeatherError,
)

from .openweather_client import (
    fetch_hourly as owm_fetch,
    OWMError,
)


class WeatherProviderError(Exception):
    pass


def get_weather_hourly(
    lat: float,
    lon: float,
    *,
    provider: str = "openmeteo",
    days: int = 5,
    hours: int | None = None,
    prefer: Optional[str] = None,
) -> Dict[str, Any]:

    # "prefer" is the newer interface used by the
    # /sources/wx/provider endpoint.
    #
    # If prefer is supplied, it takes precedence.
    selected_provider = prefer or provider

    try:

        if selected_provider == "openmeteo":

            return {
                "provider": "openmeteo",
                **om_fetch(
                    lat,
                    lon,
                    days=days,
                ),
            }

        elif selected_provider == "openweather":

            return {
                "provider": "openweather",
                **owm_fetch(
                    lat,
                    lon,
                    days=days,
                    hours=hours,
                ),
            }

        elif selected_provider == "auto":

            try:

                return {
                    "provider": "openmeteo",
                    **om_fetch(
                        lat,
                        lon,
                        days=days,
                    ),
                }

            except Exception:

                return {
                    "provider": "openweather",
                    **owm_fetch(
                        lat,
                        lon,
                        days=days,
                        hours=hours,
                    ),
                }

        else:

            raise WeatherProviderError(
                f"Unknown weather provider: {selected_provider}"
            )

    except (OMWeatherError, OWMError) as e:

        raise WeatherProviderError(str(e)) from e


# Backwards compatibility
get_hourly_weather = get_weather_hourly