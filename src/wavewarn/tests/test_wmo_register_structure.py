
import httpx
import pytest

from wavewarn.heatwave.cap_registry_loader import load_wmo_register


pytestmark = pytest.mark.integration  # hits the live WMO register

WMO_REGISTER_URL = "https://alertingauthority.wmo.int/"


def test_wmo_register_contains_country_selector():
    sources = load_wmo_register()

    assert sources
    assert "html" in sources[0]

    html = sources[0]["html"]

    assert "memberCode" in html
    assert 'radio-IN' in html
    assert "India" in html


def test_wmo_register_country_selector_contains_submit_target():
    sources = load_wmo_register()

    html = sources[0]["html"]

    member_code_index = html.find("memberCode")

    assert member_code_index != -1

    surrounding_html = html[
        member_code_index - 2000 : member_code_index + 2500
    ]

    assert "<form" in surrounding_html
    assert "memberCode" in surrounding_html
    assert "selectMember" in surrounding_html


def test_wmo_register_country_selector_has_submission_details():
    sources = load_wmo_register()

    html = sources[0]["html"]

    member_code_index = html.find("memberCode")

    assert member_code_index != -1

    surrounding_html = html[
        member_code_index - 2500 : member_code_index + 1000
    ]

    print("\n--- WMO COUNTRY FORM ---")
    print(surrounding_html)
    print("--- END WMO COUNTRY FORM ---")

    assert "selectMember" in surrounding_html
    assert "memberCode" in surrounding_html


def test_wmo_register_can_load_india_authority_page():
    sources = load_wmo_register()

    html = sources[0]["html"]

    csrf_index = html.find('name="csrfToken"')

    assert csrf_index != -1

    csrf_start = html.find('value="', csrf_index)

    assert csrf_start != -1

    csrf_start += len('value="')

    csrf_end = html.find('"', csrf_start)

    assert csrf_end != -1

    csrf_token = html[csrf_start:csrf_end]

    assert csrf_token

    with httpx.Client(
        timeout=30.0,
        follow_redirects=True,
    ) as client:
        response = client.post(
            WMO_REGISTER_URL,
            data={
                "memberCode": "IN",
                "csrfToken": csrf_token,
            },
        )

    assert response.status_code == 200
    assert "India" in response.text

    print("\n--- INDIA PAGE ---")
    print("URL:", response.url)
    print("HTML length:", len(response.text))
    print(response.text[:5000])
    print("--- END INDIA PAGE ---")


def test_wmo_india_page_contains_authority_information():
    sources = load_wmo_register()

    html = sources[0]["html"]

    csrf_index = html.find('name="csrfToken"')

    assert csrf_index != -1

    csrf_start = html.find('value="', csrf_index)

    assert csrf_start != -1

    csrf_start += len('value="')

    csrf_end = html.find('"', csrf_start)

    assert csrf_end != -1

    csrf_token = html[csrf_start:csrf_end]

    assert csrf_token

    with httpx.Client(
        timeout=30.0,
        follow_redirects=True,
    ) as client:
        response = client.post(
            WMO_REGISTER_URL,
            data={
                "memberCode": "IN",
                "csrfToken": csrf_token,
            },
        )

    assert response.status_code == 200

    india_html = response.text

    print("\n--- INDIA AUTHORITY KEYWORDS ---")

    for keyword in [
        "India",
        "Authority",
        "CAP",
        "Feed",
        "Meteorological",
        "IMD",
        "NDMA",
    ]:
        print(keyword, "=>", keyword in india_html)

    print("--- END KEYWORDS ---")

    assert "India" in india_html


def test_wmo_india_page_prints_all_feed_occurrences():
    sources = load_wmo_register()

    html = sources[0]["html"]

    csrf_index = html.find('name="csrfToken"')
    assert csrf_index != -1

    csrf_start = html.find('value="', csrf_index)
    assert csrf_start != -1

    csrf_start += len('value="')
    csrf_end = html.find('"', csrf_start)
    assert csrf_end != -1

    csrf_token = html[csrf_start:csrf_end]
    assert csrf_token

    with httpx.Client(
        timeout=30.0,
        follow_redirects=True,
    ) as client:
        response = client.post(
            WMO_REGISTER_URL,
            data={
                "memberCode": "IN",
                "csrfToken": csrf_token,
            },
        )

    assert response.status_code == 200

    india_html = response.text

    print("\n--- INDIA FEED OCCURRENCES ---")

    search_start = 0
    occurrence_count = 0

    while True:
        feed_index = india_html.lower().find("feed", search_start)

        if feed_index == -1:
            break

        occurrence_count += 1

        start = max(0, feed_index - 500)
        end = min(len(india_html), feed_index + 1000)

        print(f"\n--- OCCURRENCE {occurrence_count} ---")
        print("Position:", feed_index)
        print(india_html[start:end])

        search_start = feed_index + 4

    print("\nTotal feed occurrences:", occurrence_count)
    print("--- END INDIA FEED OCCURRENCES ---")

    assert occurrence_count > 0
