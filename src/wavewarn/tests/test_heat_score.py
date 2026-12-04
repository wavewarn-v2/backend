import pytest

from wavewarn.heatwave.heat_score import (
    display_heat_stress_score,
    hourly_heat_assessment,
)


def tier_from_score(score):
    """The display-scale boundaries the score is anchored to."""
    if score >= 80:
        return "extreme"
    if score >= 60:
        return "high"
    if score >= 40:
        return "moderate"
    if score >= 20:
        return "caution"
    return "safe"


GRID = [(t, rh) for t in range(15, 49) for rh in range(10, 101, 10)]


def test_score_and_tier_never_disagree():
    for t, rh in GRID:
        a = hourly_heat_assessment(float(t), float(rh))
        assert tier_from_score(a["score"]) == a["tier"], (t, rh, a)


def test_score_and_tier_agree_with_sun_and_wind():
    for t, rh in GRID[::7]:
        a = hourly_heat_assessment(float(t), float(rh), wind_speed_kmh=4.0, solar_radiation_wm2=850.0)
        assert tier_from_score(a["score"]) == a["tier"], (t, rh, a)


def test_score_is_in_range_and_never_falls_when_it_gets_hotter():
    for rh in (20.0, 50.0, 80.0):
        last = -1
        for t in range(15, 50):
            s = hourly_heat_assessment(float(t), rh)["score"]
            assert 0 <= s <= 100
            assert s >= last
            last = s


def test_boundaries_sit_on_20_40_60_80():
    assert display_heat_stress_score(26.7, None) == 20      # caution starts
    assert display_heat_stress_score(32.2, None) == 40      # moderate starts
    assert display_heat_stress_score(40.6, None) == 60      # high starts
    assert display_heat_stress_score(54.4, None) == 80      # extreme starts
    assert display_heat_stress_score(40.59, None) == 59     # just below stays in the lower tier
    assert display_heat_stress_score(None, 32.0) == 80


def test_strongest_indicator_wins():
    assert display_heat_stress_score(26.7, 32.0) == 80
    assert display_heat_stress_score(54.4, 23.0) == 80


def test_missing_data_is_unknown_not_safe():
    a = hourly_heat_assessment(None, 50.0)
    assert a["tier"] == "unknown" and a["score"] == 0
    assert hourly_heat_assessment(30.0, None)["tier"] == "unknown"
    assert display_heat_stress_score(None, None) == 0


def test_hot_humid_hour_is_dangerous_and_cool_hour_is_safe():
    assert hourly_heat_assessment(38.0, 60.0)["tier"] in ("high", "extreme")
    assert hourly_heat_assessment(21.0, 50.0)["tier"] == "safe"


def test_assessment_reports_the_real_indicators():
    a = hourly_heat_assessment(36.0, 55.0, 6.0, 700.0)
    assert a["heat_index_c"] is not None
    assert a["wbgt_proxy_c"] is not None
    assert a["apparent_temperature_c"] is not None
