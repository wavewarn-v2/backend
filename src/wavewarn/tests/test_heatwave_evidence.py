from wavewarn.heatwave.cap_models import CAPAlert
from wavewarn.heatwave.heatwave_evidence import (
    build_heatwave_evidence,
)


def test_weather_and_official_warning_agree():
    alerts = [
        CAPAlert(
            event="Heatwave Warning",
            severity="Severe",
        )
    ]

    evidence = build_heatwave_evidence(
        weather_heatwave=True,
        alerts=alerts,
    )

    assert evidence.weather_heatwave is True
    assert evidence.official_heat_warning is True
    assert evidence.official_alert_count == 1
    assert evidence.highest_official_severity == "Severe"
    assert evidence.confidence_signal == "strong_agreement"


def test_weather_heatwave_without_official_warning():
    evidence = build_heatwave_evidence(
        weather_heatwave=True,
        alerts=[],
    )

    assert evidence.weather_heatwave is True
    assert evidence.official_heat_warning is False
    assert evidence.confidence_signal == "weather_only"


def test_official_warning_without_weather_heatwave():
    alerts = [
        CAPAlert(
            event="Extreme Heat Warning",
            severity="Extreme",
        )
    ]

    evidence = build_heatwave_evidence(
        weather_heatwave=False,
        alerts=alerts,
    )

    assert evidence.weather_heatwave is False
    assert evidence.official_heat_warning is True
    assert evidence.highest_official_severity == "Extreme"
    assert evidence.confidence_signal == "official_warning_only"


def test_non_heat_alert_is_ignored():
    alerts = [
        CAPAlert(
            event="Flood Warning",
            severity="Severe",
        )
    ]

    evidence = build_heatwave_evidence(
        weather_heatwave=False,
        alerts=alerts,
    )

    assert evidence.official_heat_warning is False
    assert evidence.official_alert_count == 0
    assert evidence.confidence_signal == "no_heatwave_evidence"