"""
Weather type for each forecast hour, for the app's icon.

Open-Meteo gives a WMO weather code; OpenWeather gives its own condition id,
which is mapped to the nearest WMO code. When neither is present the type is
guessed from cloud cover alone (and says so with source="cloud_cover").
"""

from __future__ import annotations

from typing import Optional, Tuple

# condition key -> label shown in the app
LABELS = {
    "clear": "Clear",
    "mostly_clear": "Mostly clear",
    "partly_cloudy": "Partly cloudy",
    "cloudy": "Cloudy",
    "fog": "Fog or haze",
    "drizzle": "Drizzle",
    "rain": "Rain",
    "showers": "Showers",
    "thunderstorm": "Thunderstorm",
    "snow": "Snow",
}


def condition_from_wmo(code: Optional[float]) -> Optional[str]:
    if code is None:
        return None
    c = int(code)
    if c == 0:
        return "clear"
    if c == 1:
        return "mostly_clear"
    if c == 2:
        return "partly_cloudy"
    if c == 3:
        return "cloudy"
    if c in (45, 48):
        return "fog"
    if 51 <= c <= 57:
        return "drizzle"
    if 61 <= c <= 67:
        return "rain"
    if 71 <= c <= 77 or c in (85, 86):
        return "snow"
    if 80 <= c <= 82:
        return "showers"
    if 95 <= c <= 99:
        return "thunderstorm"
    return None


def wmo_from_owm(owm_id: Optional[int]) -> Optional[int]:
    """OpenWeather condition id -> nearest WMO weather code."""
    if owm_id is None:
        return None
    i = int(owm_id)
    if 200 <= i < 300:
        return 95
    if 300 <= i < 400:
        return 53
    if 520 <= i < 532:
        return 81
    if 500 <= i < 600:
        return 63
    if 600 <= i < 700:
        return 73
    if 700 <= i < 800:
        return 45
    return {800: 0, 801: 1, 802: 2, 803: 3, 804: 3}.get(i)


def condition_from_cloud(cloud: Optional[float]) -> Optional[str]:
    if cloud is None:
        return None
    if cloud >= 85:
        return "cloudy"
    if cloud >= 50:
        return "partly_cloudy"
    if cloud >= 20:
        return "mostly_clear"
    return "clear"


def hour_condition(code: Optional[float], cloud: Optional[float]) -> Tuple[Optional[str], Optional[str]]:
    """(condition key, source) for one hour."""
    c = condition_from_wmo(code)
    if c:
        return c, "weather_code"
    c = condition_from_cloud(cloud)
    return (c, "cloud_cover") if c else (None, None)
