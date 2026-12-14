# src/wavewarn/heatwave/cap_location.py

from math import cos, radians, sqrt
from typing import Iterable, List, Tuple

from .cap_models import CAPArea


EARTH_RADIUS_KM = 6371.0


def _parse_coordinate_pair(value: str) -> Tuple[float, float]:
    """
    Parse a CAP coordinate pair.

    CAP uses:
        latitude,longitude

    for both circle and polygon coordinates.
    """

    parts = value.strip().split(",")

    if len(parts) != 2:
        raise ValueError(
            f"Invalid coordinate pair: {value!r}"
        )

    latitude = float(parts[0].strip())
    longitude = float(parts[1].strip())

    if not -90 <= latitude <= 90:
        raise ValueError(
            f"Invalid latitude: {latitude}"
        )

    if not -180 <= longitude <= 180:
        raise ValueError(
            f"Invalid longitude: {longitude}"
        )

    return latitude, longitude


def _distance_km(
    latitude1: float,
    longitude1: float,
    latitude2: float,
    longitude2: float,
) -> float:
    """
    Calculate approximate great-circle distance using the
    haversine formula.
    """

    from math import atan2, cos, radians, sin, sqrt

    lat1 = radians(latitude1)
    lat2 = radians(latitude2)

    delta_lat = radians(latitude2 - latitude1)
    delta_lon = radians(longitude2 - longitude1)

    a = (
        sin(delta_lat / 2) ** 2
        + cos(lat1)
        * cos(lat2)
        * sin(delta_lon / 2) ** 2
    )

    c = 2 * atan2(sqrt(a), sqrt(1 - a))

    return EARTH_RADIUS_KM * c

def point_in_circle(
    latitude: float,
    longitude: float,
    circle: str,
) -> bool:
    """
    Determine whether a coordinate lies inside a CAP circle.

    CAP circle format:

        latitude,longitude radius

    where radius is expressed in kilometres.
    """

    parts = circle.strip().split()

    if len(parts) != 2:
        raise ValueError(
            f"Invalid CAP circle: {circle!r}"
        )

    center_latitude, center_longitude = (
        _parse_coordinate_pair(parts[0])
    )

    radius_km = float(parts[1])

    if radius_km < 0:
        raise ValueError(
            f"Invalid CAP circle radius: {radius_km}"
        )

    distance = _distance_km(
        latitude,
        longitude,
        center_latitude,
        center_longitude,
    )

    return distance <= radius_km


def point_in_polygon(
    latitude: float,
    longitude: float,
    polygon: str,
) -> bool:
    """
    Determine whether a coordinate lies inside a CAP polygon.

    CAP polygon format:

        lat1,lon1 lat2,lon2 lat3,lon3 ...

    Uses the ray-casting algorithm.
    """

    points = [
        _parse_coordinate_pair(value)
        for value in polygon.strip().split()
    ]

    if len(points) < 3:
        return False

    inside = False

    j = len(points) - 1

    for i in range(len(points)):
        latitude_i, longitude_i = points[i]
        latitude_j, longitude_j = points[j]

        intersects = (
            (latitude_i > latitude)
            != (latitude_j > latitude)
            and longitude
            < (
                (longitude_j - longitude_i)
                * (latitude - latitude_i)
                / (latitude_j - latitude_i)
                + longitude_i
            )
        )

        if intersects:
            inside = not inside

        j = i

    return inside


def point_in_area(
    latitude: float,
    longitude: float,
    area: CAPArea,
) -> bool:
    """
    Determine whether a coordinate falls inside any geometry
    represented by a CAPArea.
    """

    for circle in area.circle:
        if point_in_circle(
            latitude,
            longitude,
            circle,
        ):
            return True

    for polygon in area.polygon:
        if point_in_polygon(
            latitude,
            longitude,
            polygon,
        ):
            return True

    return False


def alert_covers_location(
    latitude: float,
    longitude: float,
    areas: Iterable[CAPArea],
) -> bool:
    """
    Determine whether any CAP alert area covers the requested
    latitude/longitude.
    """

    return any(
        point_in_area(
            latitude,
            longitude,
            area,
        )
        for area in areas
    )


def filter_alerts_by_location(
    latitude: float,
    longitude: float,
    alerts: Iterable,
) -> List:
    """
    Return only CAP alerts whose geographic area covers
    the requested latitude/longitude.

    Alerts without matching geometry are excluded because
    their applicability to the requested coordinate cannot
    be established from CAP geometry alone.
    """

    return [
        alert
        for alert in alerts
        if alert_covers_location(
            latitude,
            longitude,
            alert.areas,
        )
    ]
