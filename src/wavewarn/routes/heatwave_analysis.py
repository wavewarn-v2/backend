
# src/wavewarn/routes/heatwave_analysis.py

"""
WaveWarn Heatwave Analysis Routes

Paths:
- /heatwave/analysis/daily

This route combines:

1. WaveWarn's weather-based heatwave model
2. Official CAP warning information
3. The heatwave evidence engine

Important:
An absence of an official CAP warning does NOT mean that
there is no heatwave.
"""

from __future__ import annotations

from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from threading import Lock
from typing import Any, Dict, List, Optional, Set, Tuple

from fastapi import APIRouter, HTTPException, Query

from ..heatwave.cap_official import (
    OfficialAlertResult,
    get_cached_official_alerts_for_location,
    get_official_alerts_for_location,
    refresh_official_alerts_for_location,
)
from ..heatwave.heatwave_evidence import (
    build_heatwave_evidence,
)
from ..heatwave.heatwave_math import (
    TIER_ORDER,
    calculate_hourly_heat_metrics,
    daily_heatwave_candidate,
    nighttime_recovery_score,
    nighttime_recovery_tier,
)
from ..utils.openmeteo_weather_client import (
    fetch_weather_hourly,
)
from ..utils.openmeteo_time import local_today_iso
from ..utils.settings import CFG  # noqa: F401
from ..utils.weather_provider import get_weather_hourly


router = APIRouter(
    prefix="/heatwave/analysis",
    tags=["heatwave-analysis"],
)


NIGHT_START_HOUR = 20
NIGHT_END_HOUR = 6
MIN_HEATWAVE_DAYS = 3


# ---------------------------------------------------------------------------
# Background official CAP refresh
# ---------------------------------------------------------------------------

# Only a small number of official refreshes should run concurrently.
#
# The external WMO/authority feeds are the slow part of this subsystem,
# so allowing every request to create its own thread would simply move
# the bottleneck elsewhere.
_OFFICIAL_REFRESH_EXECUTOR = ThreadPoolExecutor(
    max_workers=2,
    thread_name_prefix="wavewarn-cap",
)

_OFFICIAL_REFRESH_LOCK = Lock()

_OFFICIAL_REFRESH_IN_PROGRESS: Set[
    Tuple[str, float, float]
] = set()


def _official_refresh_key(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> Tuple[str, float, float]:
    return (
        country_code.strip().upper(),
        round(float(latitude), 6),
        round(float(longitude), 6),
    )


def _background_refresh_done(
    key: Tuple[str, float, float],
    future,
) -> None:
    """
    Release the in-progress marker when a background refresh finishes.

    The exception is intentionally consumed here because a background
    refresh must never crash the request process.
    """
    try:
        future.result()
    except Exception:
        pass
    finally:
        with _OFFICIAL_REFRESH_LOCK:
            _OFFICIAL_REFRESH_IN_PROGRESS.discard(
                key
            )


def _schedule_official_refresh(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> bool:
    """
    Schedule one background official CAP refresh for a location.

    Returns True when a new refresh was scheduled.

    Returns False when a refresh is already running.
    """
    key = _official_refresh_key(
        country_code=country_code,
        latitude=latitude,
        longitude=longitude,
    )

    with _OFFICIAL_REFRESH_LOCK:
        if key in _OFFICIAL_REFRESH_IN_PROGRESS:
            return False

        _OFFICIAL_REFRESH_IN_PROGRESS.add(key)

    try:
        future = (
            _OFFICIAL_REFRESH_EXECUTOR.submit(
                refresh_official_alerts_for_location,
                country_code=country_code,
                latitude=latitude,
                longitude=longitude,
            )
        )

        future.add_done_callback(
            lambda completed_future: (
                _background_refresh_done(
                    key,
                    completed_future,
                )
            )
        )

    except Exception:
        with _OFFICIAL_REFRESH_LOCK:
            _OFFICIAL_REFRESH_IN_PROGRESS.discard(
                key
            )

        return False

    return True


def _safe_float(value: Any) -> Optional[float]:
    if value is None:
        return None

    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def _parse_hour(
    timestamp: str,
) -> Optional[int]:
    try:
        return datetime.fromisoformat(
            timestamp.replace(
                "Z",
                "+00:00",
            )
        ).hour
    except (TypeError, ValueError):
        return None


def _parse_date(
    timestamp: str,
) -> Optional[str]:
    try:
        return datetime.fromisoformat(
            timestamp.replace(
                "Z",
                "+00:00",
            )
        ).date().isoformat()
    except (TypeError, ValueError):
        return None


def _tier_from_heat_metrics(
    heat_index_c: Optional[float],
    wbgt_proxy_c: Optional[float],
) -> str:
    """
    Select the stronger of the two heat indicators.

    This is deliberately independent of the general risk.py score.
    """
    tiers: List[str] = []

    if heat_index_c is not None:
        if heat_index_c >= 54.4:
            tiers.append("extreme")
        elif heat_index_c >= 40.6:
            tiers.append("high")
        elif heat_index_c >= 32.2:
            tiers.append("moderate")
        elif heat_index_c >= 26.7:
            tiers.append("caution")
        else:
            tiers.append("safe")

    if wbgt_proxy_c is not None:
        if wbgt_proxy_c >= 32:
            tiers.append("extreme")
        elif wbgt_proxy_c >= 29:
            tiers.append("high")
        elif wbgt_proxy_c >= 26:
            tiers.append("moderate")
        elif wbgt_proxy_c >= 23:
            tiers.append("caution")
        else:
            tiers.append("safe")

    if not tiers:
        return "safe"

    return max(
        tiers,
        key=lambda tier: TIER_ORDER[tier],
    )


def _display_heat_stress_score(
    heat_index_c: Optional[float],
    wbgt_proxy_c: Optional[float],
) -> int:
    """
    Produce a display-only 0-100 heat-stress score.

    This is NOT the old risk.py score and is not presented as
    a scientifically validated universal heatwave index.
    """
    values = [
        value
        for value in (
            heat_index_c,
            wbgt_proxy_c,
        )
        if value is not None
    ]

    if not values:
        return 0

    strongest = max(values)

    score = (
        (strongest - 25.0)
        / 20.0
    ) * 100.0

    return int(
        round(
            max(
                0.0,
                min(
                    100.0,
                    score,
                ),
            )
        )
    )


def _average(
    values: List[float],
) -> Optional[float]:
    if not values:
        return None

    return round(
        sum(values) / len(values),
        2,
    )


def _maximum(
    values: List[float],
) -> Optional[float]:
    if not values:
        return None

    return round(
        max(values),
        2,
    )


def _minimum(
    values: List[float],
) -> Optional[float]:
    if not values:
        return None

    return round(
        min(values),
        2,
    )


def _find_heatwave_spells(
    daily_metrics: List[Dict[str, Any]],
    minimum_days: int = MIN_HEATWAVE_DAYS,
) -> List[Dict[str, Any]]:
    """
    Find consecutive days where the WaveWarn heatwave candidate
    is true.

    The persistence threshold is deliberately kept separate from
    the daily candidate calculation.
    """
    spells: List[Dict[str, Any]] = []

    current: List[Dict[str, Any]] = []

    for day in daily_metrics:
        if day.get(
            "heatwave_candidate"
        ):
            current.append(day)
            continue

        if len(current) >= minimum_days:
            spells.append(
                {
                    "start_date": (
                        current[0]["date"]
                    ),
                    "end_date": (
                        current[-1]["date"]
                    ),
                    "days": len(current),
                    "severity": max(
                        (
                            item[
                                "daytime_peak_tier"
                            ]
                            for item in current
                        ),
                        key=lambda tier: (
                            TIER_ORDER[tier]
                        ),
                    ),
                }
            )

        current = []

    if len(current) >= minimum_days:
        spells.append(
            {
                "start_date": (
                    current[0]["date"]
                ),
                "end_date": (
                    current[-1]["date"]
                ),
                "days": len(current),
                "severity": max(
                    (
                        item[
                            "daytime_peak_tier"
                        ]
                        for item in current
                    ),
                    key=lambda tier: (
                        TIER_ORDER[tier]
                    ),
                ),
            }
        )

    return spells


def _find_candidate_runs(
    daily_metrics: List[Dict[str, Any]],
) -> List[Dict[str, Any]]:
    """
    Find every consecutive run of heatwave-candidate days.

    Unlike _find_heatwave_spells(), this intentionally keeps runs
    shorter than MIN_HEATWAVE_DAYS. Those shorter runs are useful
    for distinguishing a short heat event from a developing
    heatwave.
    """
    runs: List[Dict[str, Any]] = []

    current: List[Dict[str, Any]] = []

    for day in daily_metrics:
        if day.get(
            "heatwave_candidate"
        ):
            current.append(day)
            continue

        if current:
            runs.append(
                _build_candidate_run(
                    current
                )
            )

        current = []

    if current:
        runs.append(
            _build_candidate_run(
                current
            )
        )

    return runs


def _build_candidate_run(
    days: List[Dict[str, Any]],
) -> Dict[str, Any]:
    """
    Convert a consecutive candidate-day sequence into a compact
    event description.
    """
    severity = max(
        (
            item[
                "daytime_peak_tier"
            ]
            for item in days
        ),
        key=lambda tier: (
            TIER_ORDER.get(
                tier,
                0,
            )
        ),
    )

    return {
        "start_date": days[0]["date"],
        "end_date": days[-1]["date"],
        "days": len(days),
        "severity": severity,
    }


def _primary_span(
    spans: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    if not spans:
        return None

    return max(
        spans,
        key=lambda span: (
            span["days"],
            TIER_ORDER.get(
                span["severity"],
                0,
            ),
        ),
    )


def _primary_candidate_run(
    runs: List[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """
    Select the most meaningful short candidate run.

    This is only used when there is no confirmed heatwave span.
    Longer runs are preferred, followed by severity.
    """
    if not runs:
        return None

    return max(
        runs,
        key=lambda run: (
            run["days"],
            TIER_ORDER.get(
                run["severity"],
                0,
            ),
        ),
    )


def _classify_heatwave(
    *,
    daily_metrics: List[Dict[str, Any]],
    heatwave_spans: List[Dict[str, Any]],
    primary_span: Optional[Dict[str, Any]],
    minimum_days: int = MIN_HEATWAVE_DAYS,
    today_date: Optional[str] = None,
) -> Dict[str, Any]:
    """
    Classify the WaveWarn heat event state.

    V1 keeps the existing three-consecutive-candidate-day rule
    as the confirmation threshold.

    The classification layer does not replace the existing
    heatwave_active / heatwave_spans / primary_span fields.

    States:

    - none:
        No WaveWarn heatwave-candidate day was detected.

    - heat_event:
        A candidate heat day exists, but no consecutive run has
        yet reached the confirmation threshold.

    - developing:
        A current/future candidate run is building toward the
        confirmation threshold but has not reached it.

    - upcoming:
        A confirmed heatwave span starts in the future.

    - active:
        A confirmed heatwave span includes the current date.

    - ended:
        The selected confirmed span has already ended.

    The classification is intentionally based on the WaveWarn
    weather model only. Official CAP information remains a
    separate evidence signal.
    """
    today = today_date or datetime.now().date().isoformat()

    candidate_runs = _find_candidate_runs(
        daily_metrics
    )

    candidate_days = [
        day
        for day in daily_metrics
        if day.get(
            "heatwave_candidate"
        )
    ]

    if primary_span is not None:
        start_date = primary_span[
            "start_date"
        ]
        end_date = primary_span[
            "end_date"
        ]

        if start_date > today:
            status = "upcoming"
        elif (
            start_date
            <= today
            <= end_date
        ):
            status = "active"
        else:
            status = "ended"

        return {
            "status": status,
            "classification": "heatwave",
            "severity": (
                primary_span["severity"]
            ),
            "start_date": start_date,
            "end_date": end_date,
            "duration_days": (
                primary_span["days"]
            ),
            "confirmed": True,
            "minimum_consecutive_days": (
                minimum_days
            ),
            "candidate_day_count": len(
                candidate_days
            ),
        }

    if not candidate_days:
        return {
            "status": "none",
            "classification": None,
            "severity": "safe",
            "start_date": None,
            "end_date": None,
            "duration_days": 0,
            "confirmed": False,
            "minimum_consecutive_days": (
                minimum_days
            ),
            "candidate_day_count": 0,
        }

    primary_candidate = (
        _primary_candidate_run(
            candidate_runs
        )
    )

    if primary_candidate is None:
        return {
            "status": "none",
            "classification": None,
            "severity": "safe",
            "start_date": None,
            "end_date": None,
            "duration_days": 0,
            "confirmed": False,
            "minimum_consecutive_days": (
                minimum_days
            ),
            "candidate_day_count": len(
                candidate_days
            ),
        }

    # A shorter candidate run is considered "developing" only
    # when it reaches at least two consecutive candidate days.
    #
    # A single candidate day is still important, but is treated
    # as a heat event rather than prematurely calling it a
    # developing heatwave.
    if (
        primary_candidate["days"]
        >= 2
    ):
        status = "developing"
        classification = "developing_heatwave"
    else:
        status = "heat_event"
        classification = "heat_event"

    return {
        "status": status,
        "classification": classification,
        "severity": (
            primary_candidate["severity"]
        ),
        "start_date": (
            primary_candidate["start_date"]
        ),
        "end_date": (
            primary_candidate["end_date"]
        ),
        "duration_days": (
            primary_candidate["days"]
        ),
        "confirmed": False,
        "minimum_consecutive_days": (
            minimum_days
        ),
        "candidate_day_count": len(
            candidate_days
        ),
    }


def _narrative(
    *,
    heatwave_active: bool,
    primary_span: Optional[
        Dict[str, Any]
    ],
    heatwave_classification: Optional[
        Dict[str, Any]
    ],
    official_status: str,
    evidence_signal: str,
) -> str:
    """
    Build a concise human-readable explanation.

    Official CAP status is explicitly kept separate from the
    WaveWarn weather-model result.
    """
    status = (
        heatwave_classification.get(
            "status"
        )
        if heatwave_classification
        else None
    )

    if (
        heatwave_active
        and primary_span
    ):
        weather_text = (
            "WaveWarn identifies a sustained "
            "heatwave pattern from "
            f"{primary_span['start_date']} to "
            f"{primary_span['end_date']}."
        )
    elif status == "developing":
        weather_text = (
            "WaveWarn identifies a developing "
            "heatwave pattern that has not yet "
            "met the full persistence threshold."
        )
    elif status == "heat_event":
        weather_text = (
            "WaveWarn identifies a significant "
            "heat event, but it has not yet met "
            "the persistence threshold for a "
            "confirmed heatwave."
        )
    elif status == "upcoming":
        weather_text = (
            "WaveWarn identifies an upcoming "
            "heatwave in the forecast period."
        )
    elif status == "ended":
        weather_text = (
            "WaveWarn identified a heatwave "
            "earlier in the forecast period, "
            "but the selected heatwave has ended."
        )
    else:
        weather_text = (
            "WaveWarn does not identify a "
            "sustained heatwave pattern in "
            "the requested forecast period."
        )

    if (
        official_status
        == "OFFICIAL WARNING FOUND"
    ):
        official_text = (
            "An official heat-related warning "
            "applies to the location."
        )
    elif (
        official_status
        == (
            "OFFICIAL SOURCE AVAILABLE — "
            "NO MATCHING WARNING"
        )
    ):
        official_text = (
            "Official CAP sources were "
            "successfully checked, but no "
            "matching heat-related warning "
            "was found."
        )
    elif (
        official_status
        == "OFFICIAL SOURCE NOT AVAILABLE"
    ):
        official_text = (
            "No registered official CAP "
            "source was available for this "
            "country."
        )
    elif (
        official_status
        == "OFFICIAL SOURCE UNAVAILABLE"
    ):
        official_text = (
            "A registered official CAP "
            "source exists, but it could "
            "not currently be accessed."
        )
    elif (
        official_status
        == "OFFICIAL CHECK NOT PERFORMED"
    ):
        official_text = (
            "The official warning check was "
            "not performed."
        )
    else:
        official_text = (
            "The official warning-source "
            "status is unknown."
        )

    if (
        evidence_signal
        == "strong_agreement"
    ):
        evidence_text = (
            "The weather model and official "
            "warning agree."
        )
    elif (
        evidence_signal
        == "weather_only"
    ):
        evidence_text = (
            "The heatwave signal comes from "
            "the WaveWarn weather model "
            "without a matching official "
            "warning."
        )
    elif (
        evidence_signal
        == "official_warning_only"
    ):
        evidence_text = (
            "An official heat warning exists "
            "even though the WaveWarn weather "
            "model does not identify the "
            "required sustained pattern."
        )
    else:
        evidence_text = (
            "There is no combined heatwave "
            "evidence from the two available "
            "signals."
        )

    return (
        f"{weather_text} "
        f"{official_text} "
        f"{evidence_text}"
    )


def _recommendations(
    *,
    heatwave_active: bool,
    official_warning_found: bool,
    heatwave_classification: Optional[
        Dict[str, Any]
    ] = None,
) -> List[str]:
    recommendations: List[str] = []

    status = (
        heatwave_classification.get(
            "status"
        )
        if heatwave_classification
        else None
    )

    heat_concern = (
        heatwave_active
        or official_warning_found
        or status
        in {
            "heat_event",
            "developing",
            "upcoming",
            "active",
        }
    )

    if heat_concern:
        recommendations.extend(
            [
                (
                    "Stay hydrated and take "
                    "regular cooling breaks."
                ),
                (
                    "Limit prolonged exposure "
                    "during the hottest hours."
                ),
                (
                    "Use shade, ventilation, "
                    "or air conditioning where "
                    "available."
                ),
            ]
        )
    else:
        recommendations.append(
            (
                "Continue monitoring forecast "
                "conditions as they change."
            )
        )

    if official_warning_found:
        recommendations.append(
            (
                "Follow instructions issued by "
                "the relevant official authority."
            )
        )

    return recommendations


def _serialize_alert(
    alert,
) -> Dict[str, Any]:
    """
    Convert a CAPAlert dataclass into a
    JSON-safe dictionary.
    """
    return {
        "identifier": alert.identifier,
        "sender": alert.sender,
        "sent": alert.sent,
        "status": alert.status,
        "msg_type": alert.msg_type,
        "scope": alert.scope,
        "category": alert.category,
        "event": alert.event,
        "urgency": alert.urgency,
        "severity": alert.severity,
        "certainty": alert.certainty,
        "effective": alert.effective,
        "onset": alert.onset,
        "expires": alert.expires,
        "headline": alert.headline,
        "description": alert.description,
        "instruction": alert.instruction,
        "source_url": alert.source_url,
        "areas": [
            {
                "area_desc": area.area_desc,
                "polygon": area.polygon,
                "circle": area.circle,
            }
            for area in alert.areas
        ],
    }


def _build_official_payload(
    result: Optional[
        OfficialAlertResult
    ],
    *,
    status_if_missing: str,
    error: Optional[str],
) -> Dict[str, Any]:
    """
    Build the JSON representation of official CAP evidence.
    """
    if result is None:
        return {
            "status": status_if_missing,
            "source_available": False,
            "registered_feed_count": 0,
            "successful_feed_count": 0,
            "location_alert_count": 0,
            "heat_alert_count": 0,
            "highest_severity": None,
            "alerts": [],
            "error": error,
        }

    official_heat_alerts = (
        result.heat_alerts
    )

    severity_order = {
        "Unknown": 0,
        "Minor": 1,
        "Moderate": 2,
        "Severe": 3,
        "Extreme": 4,
    }

    severities = [
        alert.severity
        for alert in official_heat_alerts
        if alert.severity
    ]

    highest_severity = None

    if severities:
        highest_severity = max(
            severities,
            key=lambda severity: (
                severity_order.get(
                    severity,
                    0,
                )
            ),
        )

    return {
        "status": result.status,
        "source_available": (
            result.source_available
        ),
        "registered_feed_count": (
            result.registered_feed_count
        ),
        "successful_feed_count": (
            result.successful_feed_count
        ),
        "location_alert_count": len(
            result.alerts
        ),
        "heat_alert_count": len(
            official_heat_alerts
        ),
        "highest_severity": (
            highest_severity
        ),
        "alerts": [
            _serialize_alert(alert)
            for alert in official_heat_alerts
        ],
        "error": result.error,
    }


@router.get(
    "/daily",
    response_model=dict,
)
def heatwave_analysis_daily(
    latitude: float = Query(...),
    longitude: float = Query(...),
    country_code: Optional[str] = Query(
        default=None,
        description=(
            "ISO-2 country code used to discover "
            "official WMO/CAP warning sources."
        ),
    ),
    days: int = Query(
        default=7,
        ge=1,
        le=10,
    ),
) -> Dict[str, Any]:
    """
    Return WaveWarn's heatwave assessment plus official CAP evidence.
    """

    if not (
        -90 <= latitude <= 90
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "latitude must be between "
                "-90 and 90"
            ),
        )

    if not (
        -180 <= longitude <= 180
    ):
        raise HTTPException(
            status_code=400,
            detail=(
                "longitude must be between "
                "-180 and 180"
            ),
        )

    try:
        weather = get_weather_hourly(
            latitude,
            longitude,
            days=days,
        )
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                f"Weather data unavailable: {exc}"
            ),
        ) from exc

    hourly = weather.get(
        "hourly",
        {},
    )

    times = hourly.get(
        "time",
        [],
    ) or []

    temperatures = hourly.get(
        "temperature_2m",
        [],
    ) or []

    humidities = hourly.get(
        "relative_humidity_2m",
        [],
    ) or []

    winds = hourly.get(
        "wind_speed_10m",
        [],
    ) or []

    radiation = hourly.get(
        "shortwave_radiation",
        [],
    ) or []

    if not times:
        raise HTTPException(
            status_code=502,
            detail=(
                "Weather provider returned "
                "no hourly timestamps"
            ),
        )

    daily_buckets: Dict[
        str,
        Dict[str, Any],
    ] = defaultdict(
        lambda: {
            "all": [],
            "day": [],
            "night": [],
        }
    )

    for index, timestamp in enumerate(
        times
    ):
        date = _parse_date(timestamp)

        if date is None:
            continue

        temperature = (
            _safe_float(
                temperatures[index]
            )
            if index < len(
                temperatures
            )
            else None
        )

        humidity = (
            _safe_float(
                humidities[index]
            )
            if index < len(
                humidities
            )
            else None
        )

        wind = (
            _safe_float(
                winds[index]
            )
            if index < len(winds)
            else None
        )

        solar = (
            _safe_float(
                radiation[index]
            )
            if index < len(
                radiation
            )
            else None
        )

        if (
            temperature is None
            or humidity is None
        ):
            continue

        metrics = (
            calculate_hourly_heat_metrics(
                temperature_c=temperature,
                relative_humidity_percent=(
                    humidity
                ),
                wind_speed_kmh=wind,
                solar_radiation_wm2=solar,
            )
        )

        hour = _parse_hour(
            timestamp
        )

        bucket = daily_buckets[
            date
        ]

        bucket["all"].append(
            {
                "timestamp": timestamp,
                "hour": hour,
                "temperature_c": temperature,
                "heat_index_c": (
                    metrics.heat_index_c
                ),
                "wbgt_proxy_c": (
                    metrics.wbgt_proxy_c
                ),
                "primary_tier": (
                    metrics.primary_tier
                ),
            }
        )

        if (
            hour is not None
            and (
                hour >= NIGHT_START_HOUR
                or hour < NIGHT_END_HOUR
            )
        ):
            bucket["night"].append(
                {
                    "timestamp": timestamp,
                    "temperature_c": (
                        temperature
                    ),
                    "heat_index_c": (
                        metrics.heat_index_c
                    ),
                }
            )
        else:
            bucket["day"].append(
                {
                    "timestamp": timestamp,
                    "hour": hour,
                    "temperature_c": (
                        temperature
                    ),
                    "heat_index_c": (
                        metrics.heat_index_c
                    ),
                    "wbgt_proxy_c": (
                        metrics.wbgt_proxy_c
                    ),
                    "primary_tier": (
                        metrics.primary_tier
                    ),
                }
            )

    daily_metrics: List[
        Dict[str, Any]
    ] = []

    for date in sorted(
        daily_buckets
    ):
        bucket = daily_buckets[
            date
        ]

        all_hours = bucket["all"]
        day_hours = bucket["day"]
        night_hours = bucket["night"]

        all_temperatures = [
            item["temperature_c"]
            for item in all_hours
        ]

        day_temperatures = [
            item["temperature_c"]
            for item in day_hours
        ]

        night_temperatures = [
            item["temperature_c"]
            for item in night_hours
        ]

        day_heat_indices = [
            item["heat_index_c"]
            for item in day_hours
        ]

        night_heat_indices = [
            item["heat_index_c"]
            for item in night_hours
        ]

        day_wbgt_values = [
            item["wbgt_proxy_c"]
            for item in day_hours
        ]

        peak_tier = (
            _tier_from_heat_metrics(
                _maximum(
                    day_heat_indices
                ),
                _maximum(
                    day_wbgt_values
                ),
            )
        )

        max_temperature = _maximum(
            all_temperatures
        )

        min_temperature = _minimum(
            all_temperatures
        )

        min_night_temperature = _minimum(
            night_temperatures
        )

        max_heat_index = _maximum(
            day_heat_indices
        )

        min_night_heat_index = _minimum(
            night_heat_indices
        )

        max_wbgt_proxy = _maximum(
            day_wbgt_values
        )

        average_heat_index = _average(
            [
                item["heat_index_c"]
                for item in all_hours
            ]
        )

        average_wbgt_proxy = _average(
            [
                item["wbgt_proxy_c"]
                for item in all_hours
            ]
        )

        recovery_score = (
            nighttime_recovery_score(
                max_temperature,
                min_night_temperature,
            )
        )

        recovery_tier = (
            nighttime_recovery_tier(
                recovery_score
            )
        )

        candidate = (
            daily_heatwave_candidate(
                max_heat_index_celsius=(
                    max_heat_index
                ),
                max_wbgt_proxy_celsius=(
                    max_wbgt_proxy
                ),
                min_night_heat_index_celsius=(
                    min_night_heat_index
                ),
                min_night_temperature_celsius=(
                    min_night_temperature
                ),
            )
        )

        peak_hour: Optional[int] = None

        if day_hours:
            strongest_hour = max(
                day_hours,
                key=lambda item: (
                    item["heat_index_c"],
                    item["wbgt_proxy_c"],
                ),
            )

            peak_hour = (
                strongest_hour.get(
                    "hour"
                )
            )

        heat_stress_score = (
            _display_heat_stress_score(
                max_heat_index,
                max_wbgt_proxy,
            )
        )

        daily_metrics.append(
            {
                "date": date,
                "max_temperature_c": (
                    max_temperature
                ),
                "min_temperature_c": (
                    min_temperature
                ),
                "max_heat_index_c": (
                    max_heat_index
                ),
                "min_night_heat_index_c": (
                    min_night_heat_index
                ),
                "max_wbgt_proxy_c": (
                    max_wbgt_proxy
                ),
                "average_heat_index_c": (
                    average_heat_index
                ),
                "average_wbgt_proxy_c": (
                    average_wbgt_proxy
                ),
                "daytime_peak_tier": (
                    peak_tier
                ),
                "heat_stress_score": (
                    heat_stress_score
                ),
                "nighttime_recovery_score": (
                    recovery_score
                ),
                "nighttime_recovery_tier": (
                    recovery_tier
                ),
                "heatwave_candidate": (
                    candidate
                ),
                "peak_hour": peak_hour,
            }
        )

    heatwave_spans = (
        _find_heatwave_spells(
            daily_metrics,
            minimum_days=(
                MIN_HEATWAVE_DAYS
            ),
        )
    )

    primary_span = _primary_span(
        heatwave_spans
    )

    heatwave_active = bool(
        primary_span
    )

    # ------------------------------------------------------------
    # Heatwave event classification
    # ------------------------------------------------------------

    heatwave_classification = (
        _classify_heatwave(
            daily_metrics=daily_metrics,
            heatwave_spans=heatwave_spans,
            primary_span=primary_span,
            minimum_days=MIN_HEATWAVE_DAYS,
            today_date=local_today_iso(weather),
        )
    )

    # ------------------------------------------------------------
    # Official CAP check
    # ------------------------------------------------------------

    official_status = (
        "OFFICIAL CHECK NOT PERFORMED"
    )

    official_warning_found = False
    official_result: Optional[
        OfficialAlertResult
    ] = None

    official_error: Optional[str] = None
    official_cache_state = "not_checked"
    official_refresh_scheduled = False

    if country_code:
        normalized_country_code = (
            country_code.strip().upper()
        )

        if not normalized_country_code:
            official_status = (
                "OFFICIAL CHECK NOT PERFORMED"
            )
            official_error = (
                "country_code is required"
            )
        else:
            # ----------------------------------------------------
            # First choice: cache only.
            #
            # This NEVER performs network I/O.
            # ----------------------------------------------------
            (
                cached_result,
                cache_is_fresh,
            ) = (
                get_cached_official_alerts_for_location(
                    country_code=(
                        normalized_country_code
                    ),
                    latitude=latitude,
                    longitude=longitude,
                )
            )

            if cached_result is not None:
                official_result = (
                    cached_result
                )

                official_status = (
                    cached_result.status
                )

                official_error = (
                    cached_result.error
                )

                if cache_is_fresh:
                    official_cache_state = (
                        "fresh"
                    )
                else:
                    official_cache_state = (
                        "stale"
                    )

                    # A stale result is still useful evidence,
                    # but arrange for it to be refreshed.
                    official_refresh_scheduled = (
                        _schedule_official_refresh(
                            country_code=(
                                normalized_country_code
                            ),
                            latitude=latitude,
                            longitude=longitude,
                        )
                    )

            else:
                # ------------------------------------------------
                # No cache exists.
                #
                # We must obtain an initial official result.
                # Once this first lookup completes, future requests
                # will use the cached result.
                # ------------------------------------------------
                official_cache_state = (
                    "miss"
                )

                try:
                    official_result = (
                        get_official_alerts_for_location(
                            country_code=(
                                normalized_country_code
                            ),
                            latitude=latitude,
                            longitude=longitude,
                        )
                    )
                except Exception as exc:
                    official_result = None
                    official_error = str(
                        exc
                    )
                    official_status = (
                        "OFFICIAL SOURCE "
                        "UNAVAILABLE"
                    )
                else:
                    official_status = (
                        official_result.status
                    )
                    official_error = (
                        official_result.error
                    )

    if official_result is not None:
        official_warning_found = (
            official_result.official_warning_found
        )

    if official_result is None:
        if (
            country_code
            and official_error
        ):
            official_status = (
                "OFFICIAL SOURCE UNAVAILABLE"
            )
        elif not country_code:
            official_status = (
                "OFFICIAL CHECK NOT PERFORMED"
            )

    official_payload = (
        _build_official_payload(
            official_result,
            status_if_missing=(
                official_status
            ),
            error=official_error,
        )
    )

    # Cache information is diagnostic metadata.
    #
    # It does NOT change the meaning of the official-warning status.
    official_payload[
        "cache"
    ] = {
        "state": official_cache_state,
        "refresh_scheduled": (
            official_refresh_scheduled
        ),
    }

    # ------------------------------------------------------------
    # Evidence engine
    # ------------------------------------------------------------

    if official_result is not None:
        evidence = (
            build_heatwave_evidence(
                weather_heatwave=(
                    heatwave_active
                ),
                alerts=(
                    official_result.alerts
                ),
                latitude=latitude,
                longitude=longitude,
            )
        )
    else:
        evidence = (
            build_heatwave_evidence(
                weather_heatwave=(
                    heatwave_active
                ),
                alerts=[],
                latitude=None,
                longitude=None,
            )
        )

    evidence_signal = (
        evidence.confidence_signal
    )

    narrative = _narrative(
        heatwave_active=(
            heatwave_active
        ),
        primary_span=primary_span,
        heatwave_classification=(
            heatwave_classification
        ),
        official_status=(
            official_status
        ),
        evidence_signal=(
            evidence_signal
        ),
    )

    recommendations = _recommendations(
        heatwave_active=(
            heatwave_active
        ),
        official_warning_found=(
            official_warning_found
        ),
        heatwave_classification=(
            heatwave_classification
        ),
    )

    return {
        "location": {
            "latitude": latitude,
            "longitude": longitude,
            "country_code": (
                country_code.upper()
                if country_code
                else None
            ),
        },

        # Existing compatibility field.
        "heatwave_active": (
            heatwave_active
        ),

        # Existing event-span fields.
        "heatwave_spans": (
            heatwave_spans
        ),
        "primary_span": (
            primary_span
        ),

        # New V1 classification layer.
        #
        # This is deliberately separate from official CAP evidence.
        "heatwave": (
            heatwave_classification
        ),

        "data": {
            "weather_provider": weather.get("provider"),
            "fallback_reason": weather.get("fallback_reason"),
            "hourly_hours": len(times),
            "requested_days": days,
            "data_status": "forecast",
        },

        "daily": daily_metrics,

        "narrative": narrative,

        "recommendations": (
            recommendations
        ),

        "model": {
            "name": (
                "WaveWarn heatwave model"
            ),
            "version": (
                "heatwave-v1"
            ),
            "minimum_consecutive_days": (
                MIN_HEATWAVE_DAYS
            ),
            "classification": {
                "heat_event": (
                    "A significant WaveWarn "
                    "candidate heat period that "
                    "has not met the persistence "
                    "threshold."
                ),
                "developing_heatwave": (
                    "At least two consecutive "
                    "candidate days are building "
                    "toward the persistence "
                    "threshold."
                ),
                "heatwave": (
                    "A consecutive candidate "
                    "period meeting the configured "
                    "minimum persistence threshold."
                ),
                "timing_statuses": [
                    "none",
                    "heat_event",
                    "developing",
                    "upcoming",
                    "active",
                    "ended",
                ],
            },
            "night_window": {
                "start_hour": (
                    NIGHT_START_HOUR
                ),
                "end_hour": (
                    NIGHT_END_HOUR
                ),
            },
            "note": (
                "Heatwave assessment is a "
                "WaveWarn model and is not "
                "a universal global heatwave "
                "standard."
            ),
        },

        "official_warning": (
            official_payload
        ),

        "evidence": {
            "weather_heatwave": (
                evidence.weather_heatwave
            ),
            "official_heat_warning": (
                evidence.official_heat_warning
            ),
            "official_alert_count": (
                evidence.official_alert_count
            ),
            "highest_official_severity": (
                evidence.highest_official_severity
            ),
            "signal": (
                evidence_signal
            ),
        },
    }
