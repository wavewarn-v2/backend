import pytest

from wavewarn.heatwave.cap_registry import get_registered_feeds


@pytest.mark.integration
def test_wmo_register_returns_records():
    feeds = get_registered_feeds("IN")

    assert isinstance(feeds, list)
