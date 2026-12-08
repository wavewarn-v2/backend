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


from wavewarn.utils.aqi import aqi_no2, aqi_pm10, naqi_no2, naqi_pm10


def test_pm10_and_no2_breakpoints():
    assert naqi_pm10(50) == 50 and naqi_pm10(100) == 100 and naqi_pm10(250) == 200
    assert naqi_pm10(350) == 300 and naqi_pm10(430) == 400 and naqi_pm10(900) == 500
    assert naqi_no2(40) == 50 and naqi_no2(80) == 100 and naqi_no2(180) == 200
    assert naqi_no2(280) == 300 and naqi_no2(400) == 400
    assert aqi_pm10(54) == 50 and aqi_pm10(154) == 100 and aqi_pm10(None) is None
    assert aqi_no2(53) == 50 and aqi_no2(100) == 100


def test_dusty_day_is_led_by_pm10():
    # Typical north-India pre-monsoon dust: PM2.5 moderate, PM10 very high.
    a = compute_aqi(40.0, 20.0, "naqi", pm10_ugm3=300.0, no2_ugm3=30.0)
    assert a["dominant"] == "pm10" and a["aqi"] == 250 and a["category"] == "poor"
    assert set(a["components"]) == {"pm25", "pm10", "o3", "no2"}
    # Without PM10 the same day would read only "satisfactory".
    assert compute_aqi(40.0, 20.0, "naqi")["category"] == "satisfactory"


def test_no2_counts_in_both_standards():
    naqi = compute_aqi(10.0, 10.0, "naqi", no2_ugm3=200.0)
    assert naqi["dominant"] == "no2" and naqi["category"] == "poor"
    epa = compute_aqi(5.0, 10.0, "us_epa", no2_ugm3=188.0)  # 100 ppb
    assert epa["dominant"] == "no2" and epa["aqi"] == 100


def test_old_callers_unchanged():
    a = compute_aqi(45.0, 20.0, "us_epa")
    assert a["aqi"] == 124 and a["components"]["pm10"] is None
    assert a["dominant"] == "pm25"
    assert compute_aqi(None, None)["dominant"] is None
