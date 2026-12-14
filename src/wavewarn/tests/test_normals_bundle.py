import pytest

from wavewarn.heatwave import climatology as cl


def _normals(lat, lon, base=40.0):
    return cl.Normals(lat, lon, "test", cl.BASE_PERIOD,
                      {d: cl.DayNormal(base, 27.0, base + 2, 400) for d in range(1, 366)})


@pytest.fixture
def bundle(tmp_path, monkeypatch):
    path = tmp_path / "normals_bundle.json.gz"
    cl.write_bundle({"28.50_77.25": _normals(28.5, 77.25)}, path)
    monkeypatch.setattr(cl, "BUNDLE_PATH", path)
    monkeypatch.setattr(cl, "_bundle", None)
    monkeypatch.setattr(cl, "_mem", {})
    monkeypatch.setattr(cl, "_failed", {})
    monkeypatch.setenv("WAVEWARN_CACHE_DIR", str(tmp_path / "cache"))
    return path


def test_bundle_round_trip(bundle):
    b = cl.load_bundle(bundle)
    assert b["28.50_77.25"].for_date("2024-05-20").tmax_mean_c == 40.0


def test_bundled_cell_needs_no_network(bundle, monkeypatch):
    def no_net(*a, **k):
        raise AssertionError("network used")
    monkeypatch.setattr(cl, "fetch_archive_daily", no_net)
    n = cl.get_normals(28.55, 77.2)  # rounds to cell 28.50_77.25
    assert n is not None and n.latitude == 28.5


def test_neighbour_used_when_fetch_fails(bundle, monkeypatch):
    def limited(*a, **k):
        raise cl.RateLimited(61, daily=True)
    monkeypatch.setattr(cl, "fetch_archive_daily", limited)
    n = cl.get_normals(28.75, 77.25)  # one cell north, not bundled
    assert n is not None and (n.latitude, n.longitude) == (28.5, 77.25)
    assert cl.get_normals(19.0, 72.8) is None  # nothing bundled nearby


def test_api_key_uses_customer_host(monkeypatch):
    seen = {}

    class R:
        status_code = 200
        text = ""
        def raise_for_status(self): pass
        def json(self): return {}

    class C:
        def __init__(self, **k): pass
        def __enter__(self): return self
        def __exit__(self, *a): pass
        def get(self, url, params=None, headers=None):
            seen["url"], seen["params"] = url, params
            return R()

    monkeypatch.setattr(cl.httpx, "Client", C)
    monkeypatch.setenv("OPEN_METEO_API_KEY", "k")
    cl.fetch_archive_daily(1, 2)
    assert seen["url"] == cl.CUSTOMER_ARCHIVE_URL and seen["params"]["apikey"] == "k"


def test_shipped_bundle_loads():
    if not cl.BUNDLE_PATH.exists():
        pytest.skip("no bundled normals in this checkout")
    cells = cl.load_bundle(cl.BUNDLE_PATH)
    assert len(cells) >= 100
    delhi = cells.get("28.50_77.25")
    assert delhi is not None and 35.0 < delhi.for_date("2026-05-15").tmax_mean_c < 45.0
