from wavewarn.heatwave.cap_heatwave_adapter import (
    is_heat_related_alert,
    filter_heat_alerts,
)
from wavewarn.heatwave.cap_models import CAPAlert


def test_extreme_heat_alert_is_heat_related():
    alert = CAPAlert(
        event="Extreme Heat Warning",
    )

    assert is_heat_related_alert(alert) is True


def test_heatwave_headline_is_heat_related():
    alert = CAPAlert(
        headline="Heatwave conditions expected",
    )

    assert is_heat_related_alert(alert) is True


def test_non_heat_alert_is_not_heat_related():
    alert = CAPAlert(
        event="Thunderstorm Warning",
        headline="Severe thunderstorms expected",
    )

    assert is_heat_related_alert(alert) is False


def test_filter_heat_alerts():
    alerts = [
        CAPAlert(event="Extreme Heat Warning"),
        CAPAlert(event="Flood Warning"),
        CAPAlert(event="Heatwave Warning"),
    ]

    result = filter_heat_alerts(alerts)

    assert len(result) == 2
    assert result[0].event == "Extreme Heat Warning"
    assert result[1].event == "Heatwave Warning"