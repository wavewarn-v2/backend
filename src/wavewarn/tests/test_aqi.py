from wavewarn.utils.aqi import aqi_pm25, aqi_o3, aqi_overall, aqi_tier


def test_pm25_gap_values_no_longer_return_none():
    # 12.05 sits between the 12.0 and 12.1 table rows.
    assert aqi_pm25(12.05) == 50
    assert aqi_pm25(35.45) == 100


def test_pm25_normal_points():
    assert aqi_pm25(0) == 0
    assert aqi_pm25(12.0) == 50
    assert aqi_pm25(35.4) == 100


def test_pm25_above_table_clamps_to_500():
    assert aqi_pm25(900) == 500


def test_o3_gap_and_clamp():
    assert aqi_o3(54.6) == 50      # truncated to 54
    assert aqi_o3(500) == 300


def test_none_and_overall():
    assert aqi_pm25(None) is None
    assert aqi_overall(None, None) is None
    assert aqi_overall(12.0, 60) == aqi_o3(60)


def test_tiers():
    assert aqi_tier(None) == "unknown"
    assert aqi_tier(50) == "good"
    assert aqi_tier(120) == "unhealthy_for_sensitive"
    assert aqi_tier(400) == "hazardous"
