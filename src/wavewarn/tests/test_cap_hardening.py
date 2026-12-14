import time

import pytest

from wavewarn.heatwave import cap_feed, cap_official
from wavewarn.heatwave.cap_client import CAPClientError
from wavewarn.heatwave.cap_models import CAPAlert, CAPFeed

RSS = """<rss><channel>
<item><link>https://x.test/a.xml</link></item>
<item><link>https://x.test/b.xml</link></item>
</channel></rss>"""

ATOM = """<feed xmlns="http://www.w3.org/2005/Atom">
<entry><link rel="alternate" href="https://x.test/page.html"/>
<link type="application/cap+xml" href="https://x.test/c.xml"/></entry>
<entry><link href="/d.xml"/></entry></feed>"""


@pytest.fixture(autouse=True)
def _clean():
    cap_feed.clear_document_cache()
    cap_official.clear_official_alert_cache()
    yield
    cap_feed.clear_document_cache()
    cap_official.clear_official_alert_cache()


def test_extract_atom_links_prefers_cap():
    assert cap_feed.extract_cap_urls(ATOM, "https://x.test/feed") == [
        "https://x.test/c.xml",
        "https://x.test/d.xml",
    ]


def test_documents_cached_between_refreshes(monkeypatch):
    fetched = []
    monkeypatch.setattr(cap_feed, "fetch_cap_feed", lambda url, **k: RSS)

    def doc(url, timeout):
        fetched.append(url)
        if url.endswith("b.xml"):
            raise CAPClientError("down")
        return [CAPAlert(identifier=url)]

    monkeypatch.setattr(cap_feed, "_fetch_single_cap_alert", doc)
    first = cap_feed.fetch_cap_alerts_from_feed("https://x.test/feed")
    second = cap_feed.fetch_cap_alerts_from_feed("https://x.test/feed")
    assert [a.identifier for a in first] == ["https://x.test/a.xml"]
    assert [a.identifier for a in second] == ["https://x.test/a.xml"]
    # a.xml downloaded once; the failed b.xml is retried
    assert fetched.count("https://x.test/a.xml") == 1
    assert fetched.count("https://x.test/b.xml") == 2


def test_documents_capped(monkeypatch):
    items = "".join(f"<item><link>https://x.test/{i}.xml</link></item>" for i in range(400))
    monkeypatch.setattr(cap_feed, "fetch_cap_feed", lambda url, **k: f"<rss>{items}</rss>")
    monkeypatch.setattr(cap_feed, "_fetch_single_cap_alert", lambda u, t: [CAPAlert(identifier=u)])
    out = cap_feed.fetch_cap_alerts_from_feed("https://x.test/feed")
    assert len(out) == cap_feed.MAX_DOCUMENTS_PER_FEED


def _setup_registry(monkeypatch):
    monkeypatch.setattr(
        cap_official, "get_registered_feeds",
        lambda country_code: [CAPFeed(feed_url="https://x.test/feed")],
    )


def test_feed_shared_across_locations(monkeypatch):
    _setup_registry(monkeypatch)
    calls = []
    monkeypatch.setattr(cap_official, "fetch_cap_alerts_from_feed",
                        lambda url: calls.append(url) or [])
    for lat in (28.6, 19.0, 13.0):
        r = cap_official.get_official_alerts_for_location(
            country_code="IN", latitude=lat, longitude=77.0)
        assert r.successful_feed_count == 1
    assert len(calls) == 1


def test_failed_refresh_serves_last_good_feed(monkeypatch):
    _setup_registry(monkeypatch)
    monkeypatch.setattr(cap_official, "fetch_cap_alerts_from_feed", lambda url: [])
    cap_official.get_official_alerts_for_location(
        country_code="IN", latitude=28.6, longitude=77.0)

    # Age the feed past its TTL and make the source fail.
    with cap_official._FEED_CACHE_LOCK:
        t, a = cap_official._FEED_CACHE["https://x.test/feed"]
        cap_official._FEED_CACHE["https://x.test/feed"] = (
            t - cap_official.FEED_CACHE_TTL_SECONDS - 1, a)

    def boom(url):
        raise CAPClientError("down")

    monkeypatch.setattr(cap_official, "fetch_cap_alerts_from_feed", boom)
    r = cap_official.refresh_official_alerts_for_location(
        country_code="IN", latitude=19.0, longitude=73.0)
    assert r.successful_feed_count == 1
    assert r.stale_feed_count == 1


def test_total_failure_keeps_previous_location_result(monkeypatch):
    _setup_registry(monkeypatch)
    monkeypatch.setattr(cap_official, "fetch_cap_alerts_from_feed", lambda url: [])
    good = cap_official.get_official_alerts_for_location(
        country_code="IN", latitude=28.6, longitude=77.0)
    assert good.successful_feed_count == 1

    cap_official._FEED_CACHE.clear()  # no stale copy either

    def boom(url):
        raise CAPClientError("down")

    monkeypatch.setattr(cap_official, "fetch_cap_alerts_from_feed", boom)
    r = cap_official.refresh_official_alerts_for_location(
        country_code="IN", latitude=28.6, longitude=77.0)
    assert r.successful_feed_count == 1  # previous good answer kept

    r2 = cap_official.refresh_official_alerts_for_location(
        country_code="IN", latitude=10.0, longitude=76.0)
    assert r2.successful_feed_count == 0
    assert "CAPClientError" in (r2.error or "")
