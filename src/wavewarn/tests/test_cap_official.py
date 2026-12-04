from wavewarn.heatwave.cap_models import CAPAlert
from wavewarn.heatwave.cap_official import OfficialAlertResult


def test_official_alert_result_with_available_source():
    alert = CAPAlert(
        identifier="test-heat-alert",
    )

    result = OfficialAlertResult(
        source_available=True,
        registered_feed_count=2,
        successful_feed_count=2,
        alerts=[alert],
    )

    assert result.source_available is True
    assert result.registered_feed_count == 2
    assert result.successful_feed_count == 2
    assert result.alerts == [alert]


def test_official_alert_result_when_source_unavailable():
    result = OfficialAlertResult(
        source_available=False,
        registered_feed_count=1,
        successful_feed_count=0,
        alerts=[],
    )

    assert result.source_available is False
    assert result.registered_feed_count == 1
    assert result.successful_feed_count == 0
    assert result.alerts == []