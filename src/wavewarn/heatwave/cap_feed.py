
# src/wavewarn/heatwave/cap_feed.py

from concurrent.futures import (
    ThreadPoolExecutor,
    as_completed,
)
from typing import List
from urllib.parse import urljoin
import xml.etree.ElementTree as ET

from .cap_client import CAPClientError, fetch_cap_feed
from .cap_models import CAPAlert
from .cap_parser import CAPParserError, parse_cap_feed


# Individual CAP documents are external network resources.
#
# Fetching them concurrently prevents one slow CAP document from
# blocking every alert behind it.
MAX_CONCURRENT_CAP_REQUESTS = 8


def extract_cap_urls(
    feed_raw: str,
    feed_url: str,
) -> List[str]:
    """
    Extract individual CAP alert URLs from an RSS/Atom feed.

    The WMO-registered feed may be an RSS document whose <item>
    elements contain <link> elements pointing to individual CAP XML
    documents.
    """

    try:
        root = ET.fromstring(feed_raw)

    except ET.ParseError as exc:
        raise CAPParserError(
            "Failed to parse CAP feed XML."
        ) from exc

    cap_urls: List[str] = []

    for item in root.findall(".//item"):
        link = item.find("link")

        if link is None or not link.text:
            continue

        url = link.text.strip()

        if not url:
            continue

        url = urljoin(
            feed_url,
            url,
        )

        if url not in cap_urls:
            cap_urls.append(url)

    return cap_urls


def _fetch_single_cap_alert(
    cap_url: str,
    timeout: float,
) -> List[CAPAlert]:
    """
    Fetch and parse one individual CAP document.

    Errors are intentionally propagated to the caller so the
    concurrent coordinator can skip only this individual alert.
    """

    cap_raw = fetch_cap_feed(
        cap_url,
        timeout=timeout,
    )

    parsed_alerts = parse_cap_feed(
        cap_raw,
    )

    for alert in parsed_alerts:
        alert.source_url = cap_url

    return parsed_alerts


def fetch_cap_alerts_from_feed(
    feed_url: str,
    *,
    timeout: float = 30.0,
) -> List[CAPAlert]:
    """
    Fetch an RSS/Atom CAP feed and retrieve its individual
    CAP alert documents.

    The feed itself is only a directory of CAP alert URLs.
    Each individual CAP XML document is parsed using the
    existing parse_cap_feed() function.

    Individual CAP documents are fetched concurrently rather
    than sequentially. This prevents one slow external alert
    document from blocking every subsequent alert.

    If an individual CAP alert cannot be fetched or parsed,
    it is skipped. A failed individual alert must not be
    converted into a fake warning or "no warning" result.
    """

    # ------------------------------------------------------------------
    # STEP 1: Fetch the RSS/Atom directory.
    # ------------------------------------------------------------------

    feed_raw = fetch_cap_feed(
        feed_url,
        timeout=timeout,
    )

    cap_urls = extract_cap_urls(
        feed_raw,
        feed_url,
    )

    if not cap_urls:
        return []

    alerts: List[CAPAlert] = []

    # ------------------------------------------------------------------
    # STEP 2: Fetch individual CAP documents concurrently.
    # ------------------------------------------------------------------

    worker_count = min(
        MAX_CONCURRENT_CAP_REQUESTS,
        len(cap_urls),
    )

    with ThreadPoolExecutor(
        max_workers=worker_count,
    ) as executor:

        future_to_url = {
            executor.submit(
                _fetch_single_cap_alert,
                cap_url,
                timeout,
            ): cap_url
            for cap_url in cap_urls
        }

        for future in as_completed(
            future_to_url,
        ):
            try:
                parsed_alerts = future.result()

            except (
                CAPClientError,
                CAPParserError,
            ):
                # This individual alert failed.
                #
                # Continue processing every other CAP document.
                continue

            except Exception:
                # External CAP sources can occasionally return
                # unexpected content or trigger another network
                # exception. One bad alert must not break the
                # entire official-source check.
                continue

            alerts.extend(
                parsed_alerts,
            )

    return alerts
