# src/wavewarn/heatwave/cap_client.py

from typing import Optional

import httpx


DEFAULT_TIMEOUT = 30.0

# Fail fast on unreachable hosts; give slow-but-alive servers longer to send.
CONNECT_TIMEOUT = 5.0

# CAP feeds are small XML documents; refuse anything absurdly large.
MAX_RESPONSE_BYTES = 5 * 1024 * 1024


def _timeout(total: float) -> httpx.Timeout:
    return httpx.Timeout(total, connect=min(CONNECT_TIMEOUT, total))


def _check_size(response: httpx.Response, url: str) -> None:
    if len(response.content) > MAX_RESPONSE_BYTES:
        raise CAPClientError(f"CAP response too large: {url}")


class CAPClientError(RuntimeError):
    """Raised when a CAP feed cannot be retrieved."""


def fetch_cap_feed(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> str:
    """
    Fetch a CAP feed and return its raw content.

    This function deliberately does not parse or interpret the CAP data.
    Parsing belongs in cap_parser.py.
    """

    try:
        with httpx.Client(
            timeout=_timeout(timeout),
            follow_redirects=True,
            headers={
                "Accept": (
                    "application/atom+xml, "
                    "application/rss+xml, "
                    "application/xml, "
                    "text/xml, "
                    "application/json, "
                    "*/*"
                )
            },
        ) as client:
            response = client.get(url)

        response.raise_for_status()
        _check_size(response, url)

    except httpx.HTTPError as exc:
        raise CAPClientError(f"Failed to fetch CAP feed: {url}") from exc

    return response.text


def fetch_cap_feed_bytes(
    url: str,
    *,
    timeout: float = DEFAULT_TIMEOUT,
) -> bytes:
    """
    Fetch a CAP feed and return raw bytes.

    Raw bytes are useful when the response encoding needs to be handled
    by the parser rather than assumed by the HTTP client.
    """

    try:
        with httpx.Client(
            timeout=_timeout(timeout),
            follow_redirects=True,
            headers={
                "Accept": (
                    "application/atom+xml, "
                    "application/rss+xml, "
                    "application/xml, "
                    "text/xml, "
                    "application/json, "
                    "*/*"
                )
            },
        ) as client:
            response = client.get(url)

        response.raise_for_status()
        _check_size(response, url)

    except httpx.HTTPError as exc:
        raise CAPClientError(f"Failed to fetch CAP feed: {url}") from exc

    return response.content
