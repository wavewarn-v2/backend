"""
Forecast log: keep every heatwave forecast the backend gives out, so it can
later be scored against what actually happened (wavewarn.tools.verify_forecasts).

This is the record needed before any claim of forecast skill or any machine
learning model: months of (forecast, outcome) pairs.

Storage:
* WAVEWARN_FORECAST_DB_URL set (a Postgres connection string, e.g. the
  Supabase "Session pooler" URI): rows go to that database, written in a
  background thread so requests are not slowed. Use this on hosts whose disk
  is wiped on restart (Render free plan).
* otherwise one SQLite file (WAVEWARN_FORECAST_LOG, default
  ~/.wavewarn_cache/forecast_log.sqlite3).

Each place is rounded to its 0.25 degree grid cell and only the first
forecast per cell, issue day and target day is kept, so a busy app adds at
most 10 rows per cell per day. Set WAVEWARN_FORECAST_LOG=off to disable.
Logging never raises.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

CELL_DEG = 0.25
_lock = threading.Lock()

SCHEMA = """
CREATE TABLE IF NOT EXISTS heatwave_forecasts (
    cell_lat REAL NOT NULL,
    cell_lon REAL NOT NULL,
    issued_date TEXT NOT NULL,
    target_date TEXT NOT NULL,
    lead_days INTEGER NOT NULL,
    issued_at TEXT NOT NULL,
    country_code TEXT,
    region_type TEXT,
    rule TEXT,
    tmax_c REAL,
    tmin_c REAL,
    normal_max_c REAL,
    departure_c REAL,
    status TEXT,
    alert_level TEXT,
    heat_stress_score REAL,
    provider TEXT,
    observed_tmax_c REAL,
    observed_tmin_c REAL,
    observed_status TEXT,
    observed_source TEXT,
    PRIMARY KEY (cell_lat, cell_lon, issued_date, target_date)
);
"""


class _PgConnection:
    """
    Minimal sqlite3-like wrapper over a psycopg connection, so the log and
    verify_forecasts use the same SQL ('?' placeholders, dict-like rows).
    """

    is_postgres = True

    def __init__(self, raw):
        self._raw = raw

    @staticmethod
    def _sql(sql: str) -> str:
        return sql.replace("?", "%s")

    def execute(self, sql: str, params: Iterable[Any] = ()):
        cur = self._raw.cursor()
        cur.execute(self._sql(sql), tuple(params))
        return cur

    def executemany(self, sql: str, seq):
        cur = self._raw.cursor()
        cur.executemany(self._sql(sql), [tuple(p) for p in seq])
        return cur

    def executescript(self, script: str) -> None:
        self._raw.execute(script)

    def commit(self) -> None:
        self._raw.commit()

    def close(self) -> None:
        self._raw.close()


def db_url() -> Optional[str]:
    v = (os.getenv("WAVEWARN_FORECAST_DB_URL") or "").strip()
    return v or None


def log_enabled() -> bool:
    v = (os.getenv("WAVEWARN_FORECAST_LOG") or "").strip()
    return v.lower() not in ("off", "0", "false", "no")


def describe() -> str:
    """Where the log is kept, without any password."""
    url = db_url()
    if url and log_enabled():
        tail = url.split("@", 1)[-1]
        return f"postgres://…@{tail}"
    p = log_path()
    return str(p) if p else "off"


def log_path() -> Optional[Path]:
    v = (os.getenv("WAVEWARN_FORECAST_LOG") or "").strip()
    if v.lower() in ("off", "0", "false", "no"):
        return None
    if v:
        return Path(v)
    root = os.getenv("WAVEWARN_CACHE_DIR") or str(Path.home() / ".wavewarn_cache")
    return Path(root) / "forecast_log.sqlite3"


def connect(path: Optional[Path] = None):
    """sqlite3.Connection, a Postgres wrapper with the same calls, or None (off)."""
    if path is None and log_enabled() and db_url():
        import psycopg
        from psycopg.rows import dict_row

        raw = psycopg.connect(db_url(), connect_timeout=8, row_factory=dict_row)
        con = _PgConnection(raw)
        con.executescript(SCHEMA)
        con.commit()
        return con
    p = path or log_path()
    if p is None:
        return None
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(str(p), timeout=5)
    con.row_factory = sqlite3.Row
    con.executescript(SCHEMA)
    return con


def _cell(x: float) -> float:
    return round(round(float(x) / CELL_DEG) * CELL_DEG, 2)


def rows_from_response(resp: Dict[str, Any], issued_at: Optional[datetime] = None) -> List[Dict[str, Any]]:
    loc = resp.get("location") or {}
    lat, lon = loc.get("latitude"), loc.get("longitude")
    daily = resp.get("daily") or []
    if lat is None or lon is None or not daily:
        return []
    model = resp.get("model") or {}
    issued_at = issued_at or datetime.now(timezone.utc)
    issued_date = daily[0].get("date")  # local "today" at the place
    if not issued_date:
        return []
    out = []
    for i, d in enumerate(daily):
        hw = d.get("heatwave") or {}
        out.append({
            "cell_lat": _cell(lat), "cell_lon": _cell(lon),
            "issued_date": issued_date, "target_date": d.get("date"),
            "lead_days": i, "issued_at": issued_at.isoformat(timespec="seconds"),
            "country_code": loc.get("country_code"),
            "region_type": model.get("region_type"), "rule": model.get("rule"),
            "tmax_c": d.get("max_temperature_c"), "tmin_c": d.get("min_temperature_c"),
            "normal_max_c": hw.get("normal_max_c"), "departure_c": hw.get("departure_c"),
            "status": hw.get("status"), "alert_level": (d.get("alert") or {}).get("level"),
            "heat_stress_score": d.get("heat_stress_score"),
            "provider": (resp.get("data") or {}).get("weather_provider"),
        })
    return [r for r in out if r["target_date"]]


def insert_rows(con, rows: Iterable[Dict[str, Any]]) -> int:
    rows = list(rows)
    if not rows:
        return 0
    cols = list(rows[0].keys())
    values = f"({', '.join(cols)}) VALUES ({', '.join('?' for _ in cols)})"
    if getattr(con, "is_postgres", False):
        sql = f"INSERT INTO heatwave_forecasts {values} ON CONFLICT DO NOTHING"
        added = 0
        for r in rows:  # per row so the count of new rows is exact
            added += con.execute(sql, tuple(r[c] for c in cols)).rowcount
        con.commit()
        return added
    sql = f"INSERT OR IGNORE INTO heatwave_forecasts {values}"
    cur = con.executemany(sql, [tuple(r[c] for c in cols) for r in rows])
    con.commit()
    return cur.rowcount


def _write(rows: List[Dict[str, Any]]) -> int:
    try:
        with _lock:
            con = connect()
            if con is None:
                return 0
            try:
                return insert_rows(con, rows)
            finally:
                con.close()
    except Exception:
        return 0


def log_heatwave_forecast(resp: Dict[str, Any], background: Optional[bool] = None) -> int:
    """
    Store a /heatwave/analysis/daily response; never raises.

    Returns rows added. With a database URL the write runs in a background
    thread by default (returns the number of rows queued).
    """
    try:
        if not log_enabled():
            return 0
        rows = rows_from_response(resp)
        if not rows:
            return 0
        if background is None:
            background = db_url() is not None
        if background:
            threading.Thread(target=_write, args=(rows,), daemon=True).start()
            return len(rows)
        return _write(rows)
    except Exception:
        return 0
