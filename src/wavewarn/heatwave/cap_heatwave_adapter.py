#src/wavewarn/heatwave/cap_heatwave_adapter.py

from typing import Iterable, List

from .cap_models import CAPAlert


HEAT_EVENT_KEYWORDS = (
    "heatwave",
    "heat wave",
    "extreme heat",
    "excessive heat",
    "dangerous heat",
    "hot weather",
    "high heat",
)


def is_heat_related_alert(alert: CAPAlert) -> bool:
    """
    Determine whether an official CAP alert appears to be heat-related.

    This is only a classification of the official alert.
    It does NOT determine whether WaveWarn considers the
    weather conditions to be a heatwave.
    """

    searchable_fields = (
        alert.event,
        alert.headline,
        alert.description,
        alert.instruction,
    )

    text = " ".join(
        value.lower()
        for value in searchable_fields
        if value
    )

    return any(keyword in text for keyword in HEAT_EVENT_KEYWORDS)


def filter_heat_alerts(
    alerts: Iterable[CAPAlert],
) -> List[CAPAlert]:
    """
    Return only CAP alerts that appear to be heat-related.
    """

    return [
        alert
        for alert in alerts
        if is_heat_related_alert(alert)
    ]