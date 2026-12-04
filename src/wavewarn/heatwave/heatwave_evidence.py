from dataclasses import dataclass, field
from typing import List, Optional

from .cap_heatwave_adapter import is_heat_related_alert
from .cap_location import filter_alerts_by_location
from .cap_models import CAPAlert


@dataclass
class HeatwaveEvidence:
    weather_heatwave: bool = False
    official_heat_warning: bool = False
    official_alert_count: int = 0
    highest_official_severity: Optional[str] = None
    alerts: List[CAPAlert] = field(default_factory=list)

    @property
    def confidence_signal(self) -> str:
        if self.weather_heatwave and self.official_heat_warning:
            return "strong_agreement"

        if self.weather_heatwave:
            return "weather_only"

        if self.official_heat_warning:
            return "official_warning_only"

        return "no_heatwave_evidence"


def build_heatwave_evidence(
    *,
    weather_heatwave: bool,
    alerts: List[CAPAlert],
    latitude: Optional[float] = None,
    longitude: Optional[float] = None,
) -> HeatwaveEvidence:
    """
    Combine WaveWarn weather heatwave analysis with official
    CAP heat-related warnings.

    If latitude and longitude are provided, only alerts whose
    CAP geographic area covers that location are considered.

    If coordinates are not provided, the supplied alerts are
    evaluated without geographic filtering.

    Important:
        The absence of a matching CAP warning does NOT mean
        that a heatwave does not exist. Weather-based evidence
        remains independent.
    """

    relevant_alerts = alerts

    if latitude is not None and longitude is not None:
        relevant_alerts = filter_alerts_by_location(
            latitude,
            longitude,
            alerts,
        )

    heat_alerts = [
        alert
        for alert in relevant_alerts
        if is_heat_related_alert(alert)
    ]

    severities = {
        alert.severity
        for alert in heat_alerts
        if alert.severity
    }

    severity_order = {
        "Unknown": 0,
        "Minor": 1,
        "Moderate": 2,
        "Severe": 3,
        "Extreme": 4,
    }

    highest_severity = None

    if severities:
        highest_severity = max(
            severities,
            key=lambda value: severity_order.get(value, 0),
        )

    return HeatwaveEvidence(
        weather_heatwave=weather_heatwave,
        official_heat_warning=bool(heat_alerts),
        official_alert_count=len(heat_alerts),
        highest_official_severity=highest_severity,
        alerts=heat_alerts,
    )