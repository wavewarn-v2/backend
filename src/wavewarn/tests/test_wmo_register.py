from wavewarn.heatwave.cap_registry import get_registered_feeds


def test_wmo_register_returns_records():
    feeds = get_registered_feeds()

    assert isinstance(feeds, list)
