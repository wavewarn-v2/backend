
# src/wavewarn/heatwave/cap_feed.py

import time
from concurrent.futures import (
    ThreadPoolExecutor,
    TimeoutError as FuturesTimeout,
    as_completed,
)
from threading import Lock
from typing import Dict, List, Tuple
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

# Per-document timeout, and a deadline for one whole feed refresh, so a feed
# with hundreds of slow items cannot hold a request for minutes.
DOCUMENT_TIMEOUT = 15.0
FEED_DEADLINE_SECONDS = 45.0

# Busy feeds (India's SACHET feed can list hundreds of items) are capped to
# the first N items, which RSS/Atom feeds list newest first.
MAX_DOCUMENTS_PER_FEED = 150

# A CAP document never changes once published (updates get a new document),
# so parsed documents are cached by URL and only new items are downloaded.
DOCUMENT_CACHE_SECONDS = 24 * 60 * 60
_DOC_CACHE: Dict[str, Tuple[float, List[CAPAlert]]] = {}
_DOC_CACHE_LOCK = Lock()


def clear_document_cache() -> None:
    with _DOC_CACHE_LOCK:
        _DOC_CACHE.clear()


def _cached_document(url: str) -> List[CAPAlert] | None:
    with _DOC_CACHE_LOCK:
        hit = _DOC_CACHE.get(url)
    if hit is None or time.monotonic() - hit[0] > DOCUMENT_CACHE_SECONDS:
        return None
    return list(hit[1])


def _store_document(url: str, alerts: List[CAPAlert]) -> None:
    now = time.monotonic()
    with _DOC_CACHE_LOCK:
        _DOC_CACHE[url] = (now, list(alerts))
        for k in [k for k, (t, _) in _DOC_CACHE.items()
                  if now - t > DOCUMENT_CACHE_SECONDS]:
            _DOC_CACHE.pop(k, None)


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

    atom = "{http://www.w3.org/2005/Atom}"
    links: List[str] = []

    for item in root.findall(".//item"):
        link = item.find("link")
        if link is not None and link.text:
            links.append(link.text)

    # Atom feeds: <entry><link href="..."/></entry>
    for entry in root.findall(f".//{atom}entry"):
        chosen = None
        for link in entry.findall(f"{atom}link"):
            href = link.get("href")
            if not href:
                continue
            if chosen is None or "cap" in (link.get("type") or "").lower():
                chosen = href
        if chosen:
            links.append(chosen)

    for raw in links:
        url = raw.strip()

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

    cap_urls = cap_urls[:MAX_DOCUMENTS_PER_FEED]

    alerts: List[CAPAlert] = []
    to_fetch: List[str] = []
    for cap_url in cap_urls:
        cached = _cached_document(cap_url)
        if cached is None:
            to_fetch.append(cap_url)
        else:
            alerts.extend(cached)

    if not to_fetch:
        return alerts

    # ------------------------------------------------------------------
    # STEP 2: Fetch new CAP documents concurrently, within a deadline.
    # ------------------------------------------------------------------

    worker_count = min(
        MAX_CONCURRENT_CAP_REQUESTS,
        len(to_fetch),
    )
    doc_timeout = min(timeout, DOCUMENT_TIMEOUT)

    executor = ThreadPoolExecutor(max_workers=worker_count)
    try:
        future_to_url = {
            executor.submit(
                _fetch_single_cap_alert,
                cap_url,
                doc_timeout,
            ): cap_url
            for cap_url in to_fetch
        }

        try:
            for future in as_completed(
                future_to_url,
                timeout=FEED_DEADLINE_SECONDS,
            ):
                try:
                    parsed_alerts = future.result()
                except Exception:
                    # One bad or unreachable CAP document must not break
                    # the whole official-source check. It is not cached,
                    # so it is retried on the next refresh.
                    continue

                _store_document(future_to_url[future], parsed_alerts)
                alerts.extend(parsed_alerts)

        except FuturesTimeout:
            # Deadline reached: use what arrived; the rest is fetched on
            # the next refresh.
            pass
    finally:
        executor.shutdown(wait=False, cancel_futures=True)

    return alerts
