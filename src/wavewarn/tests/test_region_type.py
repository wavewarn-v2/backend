import pytest

from wavewarn.heatwave.region_type import (
    coast_distance_km,
    detect_region_type,
)


@pytest.mark.parametrize(
    "name,lat,lon,elev,expected",
    [
        ("Chennai", 13.08, 80.27, 7, "coastal"),
        ("Mumbai", 19.08, 72.88, 14, "coastal"),
        ("Visakhapatnam", 17.69, 83.22, 45, "coastal"),
        ("Kochi", 9.93, 76.27, 3, "coastal"),
        ("Puri", 19.81, 85.83, 3, "coastal"),
        ("Port Blair", 11.62, 92.73, 16, "coastal"),
        ("Delhi", 28.61, 77.21, 216, "plains"),
        ("Nagpur", 21.15, 79.09, 310, "plains"),
        ("Ahmedabad", 23.02, 72.57, 53, "plains"),
        ("Kolkata", 22.57, 88.36, 9, "plains"),
        ("Hyderabad", 17.39, 78.49, 542, "plains"),
        ("Bengaluru", 12.97, 77.59, 920, "plains"),
        ("Shimla", 31.10, 77.17, 2200, "hilly"),
        ("Ooty", 11.41, 76.70, 2240, "hilly"),
        ("Darjeeling", 27.04, 88.26, 2045, "hilly"),
    ],
)
def test_known_places(name, lat, lon, elev, expected):
    assert detect_region_type(lat, lon, elev).region_type == expected, name


def test_no_elevation_is_flagged_default():
    r = detect_region_type(28.61, 77.21, None)
    assert r.region_type == "plains"
    assert r.source == "default"


def test_bad_elevation_ignored():
    r = detect_region_type(28.61, 77.21, "nan")
    assert r.elevation_m is None


def test_coast_distance_reasonable():
    assert coast_distance_km(13.08, 80.27) < 10
    assert coast_distance_km(28.61, 77.21) > 800


def test_hilly_beats_coastal():
    # Western Ghats near the coast but high up
    r = detect_region_type(11.6, 76.1, 1100)
    assert r.region_type == "hilly"
