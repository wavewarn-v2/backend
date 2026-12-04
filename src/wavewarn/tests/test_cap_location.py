from wavewarn.heatwave.cap_location import filter_alerts_by_location
from wavewarn.heatwave.cap_models import CAPAlert, CAPArea


def test_filter_alerts_by_location_keeps_matching_alert():
    alert = CAPAlert(
        identifier="odisha-alert",
        areas=[
            CAPArea(
                area_desc="ODISHA",
                polygon=[
                    "18.0,82.0 18.0,88.0 23.0,88.0 23.0,82.0"
                ],
            )
        ],
    )

    result = filter_alerts_by_location(
        20.0,
        85.0,
        [alert],
    )

    assert result == [alert]


def test_filter_alerts_by_location_removes_non_matching_alert():
    alert = CAPAlert(
        identifier="odisha-alert",
        areas=[
            CAPArea(
                area_desc="ODISHA",
                polygon=[
                    "18.0,82.0 18.0,88.0 23.0,88.0 23.0,82.0"
                ],
            )
        ],
    )

    result = filter_alerts_by_location(
        12.9716,
        77.5946,
        [alert],
    )

    assert result == []