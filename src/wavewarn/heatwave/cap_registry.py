
# src/wavewarn/heatwave/cap_registry.py

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from threading import Lock
from typing import Dict, List, Optional

from .cap_models import CAPFeed
from .cap_registry_loader import (
    WMORegisterLoaderError,
    load_authority_page,
    load_country_page,
    load_wmo_register,
)
from .wmo_register_parser import (
    extract_authority_records,
    extract_country_codes,
    parse_authority_record,
)


# ---------------------------------------------------------------------------
# Registry cache configuration
# ---------------------------------------------------------------------------

# WMO authority registrations do not normally change every few seconds.
#
# Keeping this cache for one hour means normal WaveWarn requests do not
# repeatedly walk through the WMO Register.
REGISTRY_CACHE_TTL = timedelta(hours=1)


@dataclass
class _RegistryCacheEntry:
    """
    Cached WMO discovery result for one country.
    """

    feeds: List[CAPFeed]
    expires_at: datetime


_REGISTRY_CACHE: Dict[str, _RegistryCacheEntry] = {}

# Protects the cache when multiple FastAPI requests arrive concurrently.
_REGISTRY_CACHE_LOCK = Lock()


def _utc_now() -> datetime:
    """
    Return the current timezone-aware UTC datetime.
    """

    return datetime.now(timezone.utc)


def _get_cached_feeds(
    country_code: str,
) -> Optional[List[CAPFeed]]:
    """
    Return cached feeds if a fresh entry exists.

    A copy of the list is returned so callers cannot accidentally mutate
    the cached list itself.
    """

    now = _utc_now()

    with _REGISTRY_CACHE_LOCK:
        entry = _REGISTRY_CACHE.get(country_code)

        if entry is None:
            return None

        if entry.expires_at <= now:
            _REGISTRY_CACHE.pop(country_code, None)
            return None

        return list(entry.feeds)


def _cache_feeds(
    country_code: str,
    feeds: List[CAPFeed],
) -> None:
    """
    Store discovered feeds for the configured TTL.
    """

    expires_at = _utc_now() + REGISTRY_CACHE_TTL

    with _REGISTRY_CACHE_LOCK:
        _REGISTRY_CACHE[country_code] = _RegistryCacheEntry(
            feeds=list(feeds),
            expires_at=expires_at,
        )


def clear_registry_cache(
    country_code: str | None = None,
) -> None:
    """
    Clear cached WMO discovery results.

    This is mainly useful for tests or when a developer wants to force
    a fresh WMO Register discovery.

    If country_code is None, the complete cache is cleared.
    """

    with _REGISTRY_CACHE_LOCK:
        if country_code is None:
            _REGISTRY_CACHE.clear()
            return

        _REGISTRY_CACHE.pop(
            country_code.strip().upper(),
            None,
        )


def get_registered_feeds(
    country_code: str | None = None,
) -> List[CAPFeed]:
    """
    Discover WMO-registered alerting authorities and their CAP feeds.

    If country_code is provided, only that country is inspected.

    If country_code is omitted, all countries discovered from the
    WMO Register are inspected.

    Country-specific discoveries are cached for REGISTRY_CACHE_TTL.
    This prevents every WaveWarn weather request from repeatedly
    traversing the WMO Register.

    Global discovery is best-effort:
    if one country or authority cannot be loaded because of a
    temporary WMO/network failure, discovery continues with the
    remaining countries and authorities.

    A failed source is NOT represented as a CAPFeed. This prevents
    source failure from being confused with "no CAP warning".

    This function only discovers registered CAP sources.
    It does not fetch or interpret active alerts.
    """

    normalized_country: str | None = None

    if country_code is not None:
        normalized_country = country_code.strip().upper()

        if (
            len(normalized_country) != 2
            or not normalized_country.isalpha()
        ):
            raise ValueError(
                f"Invalid country code: {country_code!r}"
            )

        # ---------------------------------------------------------------
        # FAST PATH
        # ---------------------------------------------------------------
        #
        # If this country was already discovered recently, return the
        # cached result without contacting the WMO Register.
        #
        cached_feeds = _get_cached_feeds(
            normalized_country,
        )

        if cached_feeds is not None:
            return cached_feeds

    # -------------------------------------------------------------------
    # WMO REGISTER DISCOVERY
    # -------------------------------------------------------------------

    register_records = load_wmo_register()

    if not register_records:
        return []

    register_html = register_records[0].get(
        "html",
        "",
    )

    countries = extract_country_codes(
        register_html,
    )

    if normalized_country is not None:
        if normalized_country not in countries:
            raise ValueError(
                f"Country code {normalized_country!r} "
                "was not found in the WMO Register."
            )

        countries = [normalized_country]

    feeds: List[CAPFeed] = []

    for code in countries:
        try:
            country_page = load_country_page(
                code,
            )

        except WMORegisterLoaderError:
            # A temporary failure for one country must not stop
            # discovery of all other countries.
            continue

        authority_records = extract_authority_records(
            country_page.get(
                "html",
                "",
            )
        )

        for authority_record in authority_records:
            rec_id = authority_record["rec_id"]
            authority_name = authority_record["name"]

            try:
                authority_page = load_authority_page(
                    code,
                    rec_id,
                    authority_name,
                )

            except WMORegisterLoaderError:
                # A temporary failure for one authority must not
                # stop discovery of the remaining authorities.
                continue

            parsed = parse_authority_record(
                authority_page.get(
                    "html",
                    "",
                ),
                source_url=authority_page.get(
                    "source_url",
                ),
            )

            feed_urls = parsed.get(
                "feed_urls",
                [],
            )

            if not feed_urls:
                feeds.append(
                    CAPFeed(
                        country=(
                            parsed.get("country")
                            or code
                        ),
                        authority=(
                            parsed.get("authority")
                            or authority_name
                        ),
                        feed_url=None,
                        iso2=(
                            parsed.get("iso2")
                            or code
                        ),
                        language=None,
                        registered=True,
                        accessible=None,
                        status="registered_no_cap_feed",
                    )
                )

                continue

            for feed_url in feed_urls:
                feeds.append(
                    CAPFeed(
                        country=(
                            parsed.get("country")
                            or code
                        ),
                        authority=(
                            parsed.get("authority")
                            or authority_name
                        ),
                        feed_url=feed_url,
                        iso2=(
                            parsed.get("iso2")
                            or code
                        ),
                        language=None,
                        registered=True,
                        accessible=None,
                        status="registered",
                    )
                )

    # -------------------------------------------------------------------
    # CACHE COUNTRY-SPECIFIC DISCOVERY
    # -------------------------------------------------------------------

    if normalized_country is not None:
        _cache_feeds(
            normalized_country,
            feeds,
        )

    return feeds
