import re
from typing import Any, Dict, List

from bs4 import BeautifulSoup


def extract_country_codes(html: str) -> List[str]:
    """
    Extract ISO alpha-2 country codes from the WMO Register country selector.

    The WMO Register identifies countries using elements such as:
        id="radio-IN"

    Returns unique uppercase country codes.
    """

    soup = BeautifulSoup(html, "html.parser")

    country_codes: List[str] = []

    for element in soup.find_all(["input", "button", "a"]):
        element_id = element.get("id", "")

        if not element_id.startswith("radio-"):
            continue

        code = element_id.removeprefix("radio-").strip().upper()

        if len(code) == 2 and code.isalpha():
            country_codes.append(code)

    return sorted(set(country_codes))


def extract_authority_records(html: str) -> List[Dict[str, str]]:
    """
    Extract alerting-authority records from a WMO country page.

    The WMO Register does not expose authority records as normal links.
    Instead, it uses radio inputs whose onclick handler contains:

        confirmAuthority('182','India Meteorological Department')

    This function extracts the internal WMO recId and authority name
    from those handlers.

    Example result:

        [
            {
                "rec_id": "182",
                "name": "India Meteorological Department",
            },
            {
                "rec_id": "331",
                "name": "National Disaster Management Authority of India",
            },
        ]
    """

    soup = BeautifulSoup(html, "html.parser")

    authorities: List[Dict[str, str]] = []

    pattern = re.compile(
        r"confirmAuthority\(\s*['\"]([^'\"]+)['\"]\s*,\s*['\"]([^'\"]+)['\"]\s*\)"
    )

    for element in soup.find_all(
        "input",
        attrs={"name": "radAuthorityGroup"},
    ):
        onclick = element.get("onclick", "")

        match = pattern.search(onclick)

        if not match:
            continue

        rec_id = match.group(1).strip()
        name = match.group(2).strip()

        if not rec_id or not name:
            continue

        authorities.append(
            {
                "rec_id": rec_id,
                "name": name,
            }
        )

    return authorities


def parse_authority_record(
    html: str,
    *,
    source_url: str | None = None,
) -> Dict[str, Any]:
    """
    Parse an individual WMO alerting-authority record.

    Extracts:
      - OID
      - WMO Member
      - ISO 3166 codes
      - Issuing Organization
      - Hazard Categories
      - Authorization Basis
      - CAP Feed URL(s)
      - Forecasts URL
      - Alerting Area

    The parser does not interpret whether an alert is active.
    """

    soup = BeautifulSoup(html, "html.parser")

    text = soup.get_text("\n", strip=True)

    result: Dict[str, Any] = {
        "oid": None,
        "country": None,
        "iso2": None,
        "iso3": None,
        "iso_numeric": None,
        "authority": None,
        "hazard_categories": None,
        "authorization_basis": None,
        "feed_urls": [],
        "forecasts_url": None,
        "alerting_area": None,
        "source_url": source_url,
    }

    def extract_after_label(label: str) -> str | None:
        pattern = re.compile(
            rf"{re.escape(label)}\s*:\s*(.+)",
            re.IGNORECASE,
        )

        match = pattern.search(text)

        if not match:
            return None

        value = match.group(1).strip()

        return value or None

    result["oid"] = extract_after_label("OID")
    result["country"] = extract_after_label("WMO Member")
    result["authority"] = extract_after_label("Issuing Organization")
    result["hazard_categories"] = extract_after_label("Hazard Categories")
    result["authorization_basis"] = extract_after_label(
        "Authorization Basis"
    )
    result["forecasts_url"] = extract_after_label("Forecasts URL")
    result["alerting_area"] = extract_after_label("Alerting Area (NWSE)")

    iso_value = extract_after_label("ISO 3166")

    if iso_value:
        parts = iso_value.split()

        if len(parts) >= 1:
            result["iso2"] = parts[0].upper()

        if len(parts) >= 2:
            result["iso3"] = parts[1].upper()

        if len(parts) >= 3:
            result["iso_numeric"] = parts[2]

    feed_urls: List[str] = []

    for link in soup.find_all("a", href=True):
        href = link.get("href", "").strip()

        if not href:
            continue

        if "cap" in href.lower():
            feed_urls.append(href)

    # Also inspect visible text because the WMO record may display
    # CAP URLs as plain text rather than normal hyperlinks.
    url_pattern = re.compile(
        r"https?://[^\s<>\"]+",
        re.IGNORECASE,
    )

    for match in url_pattern.findall(text):
        url = match.rstrip(".,);]")

        if "cap" in url.lower():
            feed_urls.append(url)

    result["feed_urls"] = sorted(set(feed_urls))

    return result