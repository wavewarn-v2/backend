from wavewarn.heatwave.heatwave_math import (
    apparent_temperature_c,
    calculate_hourly_heat_metrics,
    heat_index_c,
    heat_index_tier,
    nighttime_recovery_score,
    wbgt_proxy_c,
)


def test_heat_index_returns_temperature_for_cool_conditions():
    value = heat_index_c(20.0, 50.0)

    assert value == 20.0


def test_heat_index_increases_under_hot_humid_conditions():
    value = heat_index_c(35.0, 70.0)

    assert value > 35.0


def test_heat_index_tiers_are_ordered():
    assert heat_index_tier(25.0) == "safe"
    assert heat_index_tier(28.0) == "caution"
    assert heat_index_tier(34.0) == "moderate"
    assert heat_index_tier(42.0) == "high"
    assert heat_index_tier(55.0) == "extreme"


def test_apparent_temperature_returns_number():
    value = apparent_temperature_c(
        35.0,
        70.0,
        5.0,
    )

    assert isinstance(value, float)


def test_wbgt_proxy_returns_number():
    value = wbgt_proxy_c(
        35.0,
        70.0,
        5.0,
        700.0,
    )

    assert isinstance(value, float)


def test_hourly_metrics_contains_all_heat_indicators():
    metrics = calculate_hourly_heat_metrics(
        temperature_c=35.0,
        relative_humidity_percent=70.0,
        wind_speed_kmh=5.0,
        solar_radiation_wm2=700.0,
    )

    assert metrics.heat_index_c > 35.0
    assert isinstance(metrics.apparent_temperature_c, float)
    assert isinstance(metrics.wbgt_proxy_c, float)
    assert metrics.primary_tier in {
        "safe",
        "caution",
        "moderate",
        "high",
        "extreme",
    }


def test_night_recovery_improves_with_larger_temperature_drop():
    poor = nighttime_recovery_score(
        daily_max_temperature_c=40.0,
        nighttime_min_temperature_c=35.0,
    )

    good = nighttime_recovery_score(
        daily_max_temperature_c=40.0,
        nighttime_min_temperature_c=24.0,
    )

    assert good > poor
    assert 0.0 <= poor <= 100.0
    assert 0.0 <= good <= 100.0