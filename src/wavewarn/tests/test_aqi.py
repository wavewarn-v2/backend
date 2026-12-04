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


# --- India CPCB NAQI -----------------------------------------------------------

from wavewarn.utils.aqi import compute_aqi, naqi_category, naqi_o3, naqi_pm25


def test_naqi_pm25_breakpoints():
    assert naqi_pm25(0) == 0
    assert naqi_pm25(30) == 50
    assert naqi_pm25(60) == 100
    assert naqi_pm25(90) == 200
    assert naqi_pm25(120) == 300
    assert naqi_pm25(250) == 400
    assert naqi_pm25(900) == 500
    assert naqi_pm25(None) is None


def test_naqi_o3_breakpoints():
    assert naqi_o3(50) == 50
    assert naqi_o3(100) == 100
    assert naqi_o3(168) == 200
    assert naqi_o3(208) == 300


def test_naqi_categories():
    assert [naqi_category(a) for a in (40, 90, 150, 250, 350, 450, None)] == [
        "good", "satisfactory", "moderate", "poor", "very_poor", "severe", "unknown"]


def test_compute_aqi_standards():
    # PM2.5 45 ug/m3: EPA "unhealthy_for_sensitive" (124) vs NAQI "satisfactory" (75)
    epa = compute_aqi(45.0, 20.0, "us_epa")
    naqi = compute_aqi(45.0, 20.0, "naqi")
    assert epa["aqi"] == 124 and epa["category"] == "unhealthy_for_sensitive"
    assert naqi["aqi"] == 75 and naqi["category"] == "satisfactory"
    # combined-risk code still gets the EPA tier
    assert naqi["tier"] == "unhealthy_for_sensitive"
    assert naqi["o3_ugm3"] == 40.0
