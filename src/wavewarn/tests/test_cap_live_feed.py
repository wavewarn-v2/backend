import pytest

from wavewarn.heatwave.cap_client import (
    fetch_cap_feed,
    CAPClientError,
)
from wavewarn.heatwave.cap_parser import parse_cap_feed
from wavewarn.heatwave.cap_registry import get_registered_feeds

pytestmark = pytest.mark.integration  # hits live services


def test_registered_cap_feeds_can_be_checked():
    feeds = get_registered_feeds("IN")

    assert feeds
    assert any(feed.feed_url for feed in feeds)


@pytest.mark.parametrize(
    "feed_url",
    [
        # We will put confirmed real CAP feed URLs here.
    ],
)
def test_real_cap_feed(feed_url):
    try:
        raw = fetch_cap_feed(feed_url)
    except CAPClientError as exc:
        pytest.skip(f"CAP feed unavailable: {exc}")

    assert raw
    assert isinstance(raw, str)

    alerts = parse_cap_feed(raw)

    assert isinstance(alerts, list)