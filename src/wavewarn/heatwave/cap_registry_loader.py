# src/wavewarn/heatwave/cap_registry_loader.py

from typing import Any, Dict, List

import httpx
from bs4 import BeautifulSoup


WMO_REGISTER_URL = "https://alertingauthority.wmo.int/"
DEFAULT_TIMEOUT = 30.0
MAX_RETRIES = 3


class WMORegisterLoaderError(RuntimeError):
    """Raised when the WMO Register cannot be loaded."""


def _create_client() -> httpx.Client:
    """
    Create a reusable HTTP client for WMO Register requests.

    A single client allows the GET/POST sequence to reuse the same
    connection/session state, including cookies.
    """

    return httpx.Client(
        timeout=DEFAULT_TIMEOUT,
        follow_redirects=True,
        headers={
            "Accept": "text/html,application/xhtml+xml",
            "User-Agent": (
                "WaveWarn/1.0 "
                "(WMO CAP alert-source discovery)"
            ),
        },
    )


def _request_with_retry(
    client: httpx.Client,
    method: str,
    url: str,
    *,
    data: Dict[str, Any] | None = None,
) -> httpx.Response:
    """
    Execute an HTTP request with limited retries.

    WMO Register occasionally closes connections without returning
    a response. Those transient transport failures are retried.

    HTTP status failures are not retried here; callers handle them
    through raise_for_status().
    """

    last_error: httpx.HTTPError | None = None

    for attempt in range(1, MAX_RETRIES + 1):
        try:
            response = client.request(
                method,
                url,
                data=data,
            )
            response.raise_for_status()
            return response

        except httpx.HTTPError as exc:
            last_error = exc

            if attempt == MAX_RETRIES:
                break

    assert last_error is not None
    raise last_error


def _extract_csrf_token(html: str) -> str:
    """
    Extract the current WMO Register CSRF token from HTML.
    """

    soup = BeautifulSoup(html, "html.parser")

    csrf_input = soup.find(
        "input",
        attrs={"name": "csrfToken"},
    )

    if not csrf_input:
        return ""

    return csrf_input.get("value", "").strip()


def load_wmo_register() -> List[Dict[str, Any]]:
    """
    Load the main WMO Register page.

    Returns the raw HTML together with the final source URL.
    """

    try:
        with _create_client() as client:
            response = _request_with_retry(
                client,
                "GET",
                WMO_REGISTER_URL,
            )

            return [
                {
                    "source_url": str(response.url),
                    "html": response.text,
                }
            ]

    except httpx.HTTPError as exc:
        raise WMORegisterLoaderError(
            "Failed to load the WMO Register."
        ) from exc


def load_country_page(country_code: str) -> Dict[str, Any]:
    """
    Load the WMO Register page for a specific country.

    The WMO Register uses a POST form containing:

        memberCode
        csrfToken

    The returned HTML contains the country's
    alerting-authority radio buttons.
    """

    country_code = country_code.strip().upper()

    if len(country_code) != 2 or not country_code.isalpha():
        raise ValueError(
            f"Invalid country code: {country_code!r}"
        )

    try:
        with _create_client() as client:
            register_response = _request_with_retry(
                client,
                "GET",
                WMO_REGISTER_URL,
            )

            csrf_token = _extract_csrf_token(
                register_response.text
            )

            response = _request_with_retry(
                client,
                "POST",
                WMO_REGISTER_URL,
                data={
                    "memberCode": country_code,
                    "csrfToken": csrf_token,
                },
            )

            return {
                "country_code": country_code,
                "source_url": str(response.url),
                "html": response.text,
            }

    except httpx.HTTPError as exc:
        raise WMORegisterLoaderError(
            f"Failed to load WMO Register page for "
            f"{country_code}."
        ) from exc


def load_authority_page(
    country_code: str,
    rec_id: str,
    issuing_organization: str,
) -> Dict[str, Any]:
    """
    Load an individual WMO alerting-authority record.

    The WMO country page uses JavaScript equivalent to:

        document.selectAuthority.recId.value = recId;
        document.selectAuthority.issuingOrganization.value = name;
        document.selectAuthority.submit();

    This function reproduces that POST directly.

    The complete GET -> country POST -> authority POST sequence
    is performed using one reusable HTTP client.
    """

    country_code = country_code.strip().upper()
    rec_id = str(rec_id).strip()
    issuing_organization = issuing_organization.strip()

    if len(country_code) != 2 or not country_code.isalpha():
        raise ValueError(
            f"Invalid country code: {country_code!r}"
        )

    if not rec_id:
        raise ValueError("rec_id cannot be empty.")

    if not issuing_organization:
        raise ValueError(
            "issuing_organization cannot be empty."
        )

    try:
        with _create_client() as client:
            register_response = _request_with_retry(
                client,
                "GET",
                WMO_REGISTER_URL,
            )

            csrf_token = _extract_csrf_token(
                register_response.text
            )

            country_response = _request_with_retry(
                client,
                "POST",
                WMO_REGISTER_URL,
                data={
                    "memberCode": country_code,
                    "csrfToken": csrf_token,
                },
            )

            csrf_token = _extract_csrf_token(
                country_response.text
            )

            response = _request_with_retry(
                client,
                "POST",
                WMO_REGISTER_URL,
                data={
                    "memberCode": country_code,
                    "issuingOrganization": (
                        issuing_organization
                    ),
                    "editor": "",
                    "password": "",
                    "recId": rec_id,
                    "csrfToken": csrf_token,
                },
            )

            return {
                "country_code": country_code,
                "rec_id": rec_id,
                "authority": issuing_organization,
                "source_url": str(response.url),
                "html": response.text,
            }

    except httpx.HTTPError as exc:
        raise WMORegisterLoaderError(
            "Failed to load WMO authority record "
            f"{rec_id} for {country_code}."
        ) from exc