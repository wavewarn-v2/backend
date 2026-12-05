from datetime import date

import pytest

from wavewarn.tools import verify_forecasts as vf
from wavewarn.utils import forecast_log as fl

def _resp(tmax=(44.0, 45.0, 30.0), status=("heatwave", "heatwave", "none")):
    return {
        "location": {"latitude": 28.61, "longitude": 77.21, "country_code": "IN"},
        "model": {"rule": "imd_style", "region_type": "plains"},
        "data": {"weather_provider": "openmeteo"},
        "daily": [
            {"date": f"2026-05-0{i + 1}", "max_temperature_c": t, "min_temperature_c": 28.0,
             "heat_stress_score": 70, "heatwave": {"status": s, "normal_max_c": 39.0, "departure_c": t - 39},
             "alert": {"level": "yellow" if s != "none" else "green"}}
            for i, (t, s) in enumerate(zip(tmax, status))
        ],
    }


@pytest.fixture(autouse=True)
def _db(tmp_path, monkeypatch):
    monkeypatch.setenv("WAVEWARN_FORECAST_LOG", str(tmp_path / "log.sqlite3"))


def test_log_and_dedupe():
    assert fl.log_heatwave_forecast(_resp()) == 3
    assert fl.log_heatwave_forecast(_resp()) == 0  # same cell, issue day: kept once
    con = fl.connect()
    rows = con.execute("SELECT * FROM heatwave_forecasts ORDER BY lead_days").fetchall()
    assert [r["lead_days"] for r in rows] == [0, 1, 2]
    assert rows[0]["cell_lat"] == 28.5 and rows[0]["cell_lon"] == 77.25


def test_off_switch(monkeypatch):
    monkeypatch.setenv("WAVEWARN_FORECAST_LOG", "off")
    assert fl.log_heatwave_forecast(_resp()) == 0


def test_bad_input_never_raises():
    assert fl.log_heatwave_forecast({"daily": "nonsense"}) == 0
    assert fl.log_heatwave_forecast({}) == 0


def test_fill_and_score(monkeypatch):
    fl.log_heatwave_forecast(_resp())
    monkeypatch.setattr(vf, "_fetch_observed",
                        lambda c, lat, lon, s, e: {"2026-05-01": (45.0, 29.0),
                                                   "2026-05-02": (39.0, 27.0),
                                                   "2026-05-03": (46.0, 30.0)})
    status = {45.0: "heatwave", 39.0: "none", 46.0: "heatwave"}
    monkeypatch.setattr(vf, "_observed_status", lambda row, hi, lo: status[hi])
    con = fl.connect()
    assert vf.fill_observations(con, today=date(2026, 6, 1)) == 3
    table = {t["lead_days"]: t for t in vf.score(con)}
    assert table[0]["hits"] == 1 and table[0]["tmax_bias_c"] == -1.0
    assert table[1]["false_alarms"] == 1
    assert table[2]["misses"] == 1


def test_recent_days_not_filled(monkeypatch):
    fl.log_heatwave_forecast(_resp())
    monkeypatch.setattr(vf, "_fetch_observed", lambda *a: pytest.fail("fetched too early"))
    assert vf.fill_observations(fl.connect(), today=date(2026, 5, 2)) == 0
