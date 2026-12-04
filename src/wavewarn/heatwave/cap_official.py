# src/wavewarn/heatwave/cap_official.py

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from threading import Lock
from typing import Dict, List, Optional, Tuple

from .cap_feed import fetch_cap_alerts_from_feed
from .cap_heatwave_adapter import is_heat_related_alert
from .cap_location import filter_alerts_by_location
from .cap_models import CAPAlert
from .cap_registry import get_registered_feeds


# ---------------------------------------------------------------------------
# Official CAP cache configuration
# ---------------------------------------------------------------------------

# A successful official-source result is considered fresh for this period.
OFFICIAL_CACHE_TTL_SECONDS = 15 * 60

# A stale result may still be served for this period while a refresh is
# performed separately.
OFFICIAL_CACHE_MAX_STALE_SECONDS = 60 * 60


@dataclass
class OfficialAlertResult:
    """
    Result of checking official CAP warning sources for a location.

    Important distinction:

    - registered_feed_count > 0:
        WMO registry says at least one CAP feed exists for the country.

    - successful_feed_count > 0:
        At least one registered feed was successfully reached and parsed.

    - alerts:
        CAP alerts that apply to the requested location.

    - status:
        Human-readable state of the official-source check.
    """

    source_available: bool
    registered_feed_count: int
    successful_feed_count: int
    alerts: List[CAPAlert]

    status: str = "UNKNOWN"
    error: Optional[str] = None

    @property
    def heat_alerts(self) -> List[CAPAlert]:
        """
        Return only location-relevant CAP alerts identified as
        heat-related by the WaveWarn CAP heat adapter.
        """
        return [
            alert
            for alert in self.alerts
            if is_heat_related_alert(alert)
        ]

    @property
    def official_warning_found(self) -> bool:
        """
        True when at least one heat-related official alert applies
        to the requested location.
        """
        return bool(self.heat_alerts)


@dataclass
class _OfficialCacheEntry:
    result: OfficialAlertResult
    fetched_at: datetime


_OFFICIAL_CACHE: Dict[
    Tuple[str, float, float],
    _OfficialCacheEntry,
] = {}

_OFFICIAL_CACHE_LOCK = Lock()


def _cache_key(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> Tuple[str, float, float]:
    """
    Build a stable location cache key.

    Six decimal places prevents insignificant floating-point differences
    from creating duplicate entries.
    """
    return (
        country_code.strip().upper(),
        round(float(latitude), 6),
        round(float(longitude), 6),
    )


def _clone_result(
    result: OfficialAlertResult,
) -> OfficialAlertResult:
    """
    Return a copy so callers cannot replace the cached alerts list.
    """
    return OfficialAlertResult(
        source_available=result.source_available,
        registered_feed_count=result.registered_feed_count,
        successful_feed_count=result.successful_feed_count,
        alerts=list(result.alerts),
        status=result.status,
        error=result.error,
    )


def _get_cached_entry(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> Tuple[Optional[OfficialAlertResult], bool]:
    """
    Return (result, is_fresh).

    Results older than OFFICIAL_CACHE_MAX_STALE_SECONDS are removed.
    Stale-but-usable results are returned with is_fresh=False.
    """
    key = _cache_key(
        country_code=country_code,
        latitude=latitude,
        longitude=longitude,
    )

    now = datetime.now(timezone.utc)

    with _OFFICIAL_CACHE_LOCK:
        entry = _OFFICIAL_CACHE.get(key)

    if entry is None:
        return None, False

    age_seconds = (
        now - entry.fetched_at
    ).total_seconds()

    if age_seconds > OFFICIAL_CACHE_MAX_STALE_SECONDS:
        with _OFFICIAL_CACHE_LOCK:
            current = _OFFICIAL_CACHE.get(key)

            if current is entry:
                _OFFICIAL_CACHE.pop(key, None)

        return None, False

    return (
        _clone_result(entry.result),
        age_seconds <= OFFICIAL_CACHE_TTL_SECONDS,
    )


def _store_cached_result(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
    result: OfficialAlertResult,
) -> None:
    """
    Store an official-source result in the in-memory cache.
    """
    key = _cache_key(
        country_code=country_code,
        latitude=latitude,
        longitude=longitude,
    )

    entry = _OfficialCacheEntry(
        result=_clone_result(result),
        fetched_at=datetime.now(timezone.utc),
    )

    with _OFFICIAL_CACHE_LOCK:
        _OFFICIAL_CACHE[key] = entry


def clear_official_alert_cache() -> None:
    """
    Clear all cached official CAP results.

    Useful for tests and development.
    """
    with _OFFICIAL_CACHE_LOCK:
        _OFFICIAL_CACHE.clear()


def _parse_cap_datetime(
    value: Optional[str],
) -> Optional[datetime]:
    """
    Parse common CAP/ISO-8601 timestamps.

    Invalid or missing values return None rather than causing the
    official-warning check to fail.
    """
    if not value:
        return None

    text = value.strip()

    if not text:
        return None

    if text.endswith("Z"):
        text = text[:-1] + "+00:00"

    try:
        parsed = datetime.fromisoformat(text)
    except ValueError:
        return None

    if parsed.tzinfo is None:
        parsed = parsed.replace(
            tzinfo=timezone.utc
        )

    return parsed.astimezone(timezone.utc)


def _is_expired(
    alert: CAPAlert,
    now: datetime,
) -> bool:
    """
    Return True only when the CAP alert explicitly has an expiry
    timestamp that has already passed.
    """
    expires = _parse_cap_datetime(alert.expires)

    if expires is None:
        return False

    return expires < now


def _deduplicate_alerts(
    alerts: List[CAPAlert],
) -> List[CAPAlert]:
    """
    Remove duplicate CAP alerts.

    CAP identifier is preferred.

    If an identifier is missing, source_url is used as a fallback.
    If neither exists, the alert is retained.
    """
    unique: List[CAPAlert] = []
    seen: set[str] = set()

    for alert in alerts:
        identifier = (
            alert.identifier or ""
        ).strip()

        source_url = (
            alert.source_url or ""
        ).strip()

        if identifier:
            key = f"id:{identifier}"
        elif source_url:
            key = f"url:{source_url}"
        else:
            unique.append(alert)
            continue

        if key in seen:
            continue

        seen.add(key)
        unique.append(alert)

    return unique


def _status_for_result(
    *,
    registered_feed_count: int,
    successful_feed_count: int,
    heat_alert_count: int,
) -> str:
    """
    Convert source/check state into an explicit official-warning status.
    """
    if registered_feed_count == 0:
        return "OFFICIAL SOURCE NOT AVAILABLE"

    if successful_feed_count == 0:
        return "OFFICIAL SOURCE UNAVAILABLE"

    if heat_alert_count > 0:
        return "OFFICIAL WARNING FOUND"

    return "OFFICIAL SOURCE AVAILABLE — NO MATCHING WARNING"


def _fetch_official_alerts_for_location(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> OfficialAlertResult:
    """
    Perform the actual external WMO/CAP lookup.

    This is the network-heavy operation.
    """
    try:
        feeds = get_registered_feeds(
            country_code=country_code
        )
    except Exception as exc:
        return OfficialAlertResult(
            source_available=False,
            registered_feed_count=0,
            successful_feed_count=0,
            alerts=[],
            status="OFFICIAL SOURCE UNAVAILABLE",
            error=(
                f"CAP registry lookup failed: {exc}"
            ),
        )

    registered_feeds = [
        feed
        for feed in feeds
        if feed.feed_url
    ]

    registered_feed_count = len(
        registered_feeds
    )

    if registered_feed_count == 0:
        return OfficialAlertResult(
            source_available=False,
            registered_feed_count=0,
            successful_feed_count=0,
            alerts=[],
            status="OFFICIAL SOURCE NOT AVAILABLE",
        )

    successful_feed_count = 0
    all_alerts: List[CAPAlert] = []

    for feed in registered_feeds:
        try:
            feed_alerts = (
                fetch_cap_alerts_from_feed(
                    feed.feed_url
                )
            )
        except Exception:
            # A failed authority must not prevent other registered
            # official sources from being checked.
            continue

        successful_feed_count += 1
        all_alerts.extend(feed_alerts)

    if not all_alerts:
        status = _status_for_result(
            registered_feed_count=(
                registered_feed_count
            ),
            successful_feed_count=(
                successful_feed_count
            ),
            heat_alert_count=0,
        )

        return OfficialAlertResult(
            source_available=(
                successful_feed_count > 0
            ),
            registered_feed_count=(
                registered_feed_count
            ),
            successful_feed_count=(
                successful_feed_count
            ),
            alerts=[],
            status=status,
        )

    all_alerts = _deduplicate_alerts(
        all_alerts
    )

    now = datetime.now(timezone.utc)

    active_alerts = [
        alert
        for alert in all_alerts
        if not _is_expired(
            alert,
            now,
        )
    ]

    location_alerts = (
        filter_alerts_by_location(
            latitude,
            longitude,
            active_alerts,
        )
    )

    heat_alerts = [
        alert
        for alert in location_alerts
        if is_heat_related_alert(alert)
    ]

    status = _status_for_result(
        registered_feed_count=(
            registered_feed_count
        ),
        successful_feed_count=(
            successful_feed_count
        ),
        heat_alert_count=len(heat_alerts),
    )

    return OfficialAlertResult(
        source_available=(
            successful_feed_count > 0
        ),
        registered_feed_count=(
            registered_feed_count
        ),
        successful_feed_count=(
            successful_feed_count
        ),
        alerts=location_alerts,
        status=status,
    )


def refresh_official_alerts_for_location(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> OfficialAlertResult:
    """
    Force a fresh official CAP lookup and update the cache.

    This function is intended for background refreshes.
    """
    country_code = (
        country_code.strip().upper()
    )

    if not country_code:
        return OfficialAlertResult(
            source_available=False,
            registered_feed_count=0,
            successful_feed_count=0,
            alerts=[],
            status="OFFICIAL CHECK NOT PERFORMED",
            error="country_code is required",
        )

    result = _fetch_official_alerts_for_location(
        country_code=country_code,
        latitude=latitude,
        longitude=longitude,
    )

    _store_cached_result(
        country_code=country_code,
        latitude=latitude,
        longitude=longitude,
        result=result,
    )

    return result


def get_cached_official_alerts_for_location(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> Tuple[
    Optional[OfficialAlertResult],
    bool,
]:
    """
    Read the official CAP cache without performing network I/O.

    Returns:

        (result, is_fresh)

    Possible states:

        (None, False)
            No usable cached result exists.

        (result, True)
            Cached result is fresh.

        (result, False)
            Cached result is stale but still usable.

    This function NEVER performs an external network request.
    """
    country_code = (
        country_code.strip().upper()
    )

    if not country_code:
        return None, False

    return _get_cached_entry(
        country_code=country_code,
        latitude=latitude,
        longitude=longitude,
    )


def get_official_alerts_for_location(
    *,
    country_code: str,
    latitude: float,
    longitude: float,
) -> OfficialAlertResult:
    """
    Get official CAP evidence for a location.

    Fresh cache entries are returned immediately.

    If no usable cache entry exists, a synchronous official lookup
    is performed.

    For stale-while-revalidate behavior, use:

        get_cached_official_alerts_for_location()

    followed by:

        refresh_official_alerts_for_location()

    from the request/background layer.
    """
    country_code = (
        country_code.strip().upper()
    )

    if not country_code:
        return OfficialAlertResult(
            source_available=False,
            registered_feed_count=0,
            successful_feed_count=0,
            alerts=[],
            status="OFFICIAL CHECK NOT PERFORMED",
            error="country_code is required",
        )

    cached_result, is_fresh = (
        _get_cached_entry(
            country_code=country_code,
            latitude=latitude,
            longitude=longitude,
        )
    )

    if cached_result is not None and is_fresh:
        return cached_result

    return refresh_official_alerts_for_location(
        country_code=country_code,
        latitude=latitude,
        longitude=longitude,
    )
