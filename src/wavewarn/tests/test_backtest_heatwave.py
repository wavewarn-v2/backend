from wavewarn.heatwave import climatology
from wavewarn.tools import backtest_heatwave as bt


class _N:
    tmax_mean_c = 40.0
    tmin_mean_c = 27.0


class _Normals:
    def for_date(self, _):
        return _N()


def _js(highs, elevation=216.0):
    dates = [f"2024-05-{17 + i:02d}" for i in range(len(highs))]
    return {"elevation": elevation, "_source": "era5",
            "daily": {"time": dates, "temperature_2m_max": highs,
                      "temperature_2m_min": [30.0] * len(highs)}}


def test_event_hit_and_control(monkeypatch):
    monkeypatch.setattr(climatology, "get_normals", lambda *a, **k: _Normals())
    case = bt.Case("Delhi", 28.58, 77.21, "2024-05-17", "2024-05-21")
    r = bt.judge(case, _js([41, 45, 46, 47.5, 42]))
    assert r["verdict"] == "HIT"
    assert r["heatwave_days"] == 3
    assert r["peak_level"] in ("yellow", "orange", "red")

    ctl = bt.Case("Delhi", 28.58, 77.21, "2024-01-10", "2024-01-12", "control")
    assert bt.judge(ctl, _js([20, 21, 22]))["verdict"] == "OK"


def test_single_day_is_partial(monkeypatch):
    monkeypatch.setattr(climatology, "get_normals", lambda *a, **k: _Normals())
    case = bt.Case("Delhi", 28.58, 77.21, "2024-05-17", "2024-05-19")
    assert bt.judge(case, _js([41, 45, 41]))["verdict"] == "PARTIAL"


def test_builtin_cases_valid():
    for c in bt.BUILTIN:
        assert c.start <= c.end and c.kind in ("event", "control")


def test_missing_normals_is_not_a_miss(monkeypatch):
    monkeypatch.setattr(climatology, "get_normals", lambda *a, **k: None)
    case = bt.Case("Kolkata", 22.57, 88.36, "2024-05-17", "2024-05-19")
    assert bt.judge(case, _js([41, 42, 43], elevation=9))["verdict"] == "NO NORMALS"
