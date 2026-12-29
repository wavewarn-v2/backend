"""
Phones registered for push alerts, and which alerts each has been sent.

Storage: the Postgres database in WAVEWARN_DB_URL (or
WAVEWARN_FORECAST_DB_URL, so one Supabase database serves both), else a
SQLite file next to the forecast log. Render's free plan wipes files on
restart, so production needs the database.

A device row holds what the server needs to check alerts for that phone
and nothing more: the FCM token, platform, persona, UTC offset (for quiet
hours) and its places (name, lat, lon, country code), with an optional
last known position for Travel Alerts. No names, emails or accounts.
"""

from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional

from .forecast_log import _PgConnection

_lock = threading.Lock()

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS push_devices (
        token TEXT PRIMARY KEY,
        platform TEXT,
        persona TEXT,
        utc_offset_min INTEGER,
        places TEXT,
        updated_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS push_sent (
        token TEXT NOT NULL,
        alert_id TEXT NOT NULL,
        sent_at TEXT NOT NULL,
        PRIMARY KEY (token, alert_id)
    )
    """,
]

MAX_PLACES = 10


def db_url() -> Optional[str]:
    for k in ("WAVEWARN_DB_URL", "WAVEWARN_FORECAST_DB_URL"):
        v = (os.getenv(k) or "").strip()
        if v:
            return v
    return None


def sqlite_path() -> Path:
    v = (os.getenv("WAVEWARN_PUSH_DB") or "").strip()
    if v:
        return Path(v)
    root = os.getenv("WAVEWARN_CACHE_DIR") or str(Path.home() / ".wavewarn_cache")
    return Path(root) / "push.sqlite3"


def connect():
    url = db_url()
    if url:
        import psycopg
        from psycopg.rows import dict_row

        con = _PgConnection(psycopg.connect(url, connect_timeout=8, row_factory=dict_row))
    else:
        p = sqlite_path()
        p.parent.mkdir(parents=True, exist_ok=True)
        con = sqlite3.connect(str(p), timeout=5, check_same_thread=False)
        con.row_factory = sqlite3.Row
    for stmt in SCHEMA:
        con.execute(stmt)
    con.commit()
    return con


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


# What a watched place is to this person. Decides which alerts it sends
# (heatwave/push_runner.ROLE_KINDS).
ROLES = ("here", "home", "work", "saved")


def _limit(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, 1) if 25 <= v <= 50 else None


def _cold_limit(x: Any) -> Optional[float]:
    try:
        v = float(x)
    except (TypeError, ValueError):
        return None
    return round(v, 1) if -5 <= v <= 20 else None


def clean_places(places: List[Dict[str, Any]]) -> List[Dict[str, Any]]:
    out = []
    for p in places[:MAX_PLACES]:
        try:
            lat, lon = float(p["lat"]), float(p["lon"])
        except (KeyError, TypeError, ValueError):
            continue
        if not (-90 <= lat <= 90 and -180 <= lon <= 180):
            continue
        out.append({
            "name": str(p.get("name") or "Saved place")[:60],
            "lat": round(lat, 4),
            "lon": round(lon, 4),
            "country_code": (str(p.get("country_code") or "")[:2].upper() or None),
            # No role (older app versions) means "send everything", as before.
            "role": role if (role := str(p.get("role") or "").lower()) in ROLES else None,
            # The person's own heat limit (feels-like), for personal alerts
            # and the morning safe-hours message.
            "heat_limit_c": _limit(p.get("heat_limit_c")),
            "cold_limit_c": _cold_limit(p.get("cold_limit_c")),
        })
    return out


def upsert_device(token: str, platform: str, persona: str, utc_offset_min: int,
                  places: List[Dict[str, Any]]) -> None:
    with _lock:
        con = connect()
        try:
            con.execute(
                "INSERT INTO push_devices (token, platform, persona, utc_offset_min, places, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT (token) DO UPDATE SET "
                "platform = excluded.platform, persona = excluded.persona, "
                "utc_offset_min = excluded.utc_offset_min, places = excluded.places, "
                "updated_at = excluded.updated_at",
                (token, platform, persona, int(utc_offset_min),
                 json.dumps(clean_places(places)), _now()),
            )
            con.commit()
        finally:
            con.close()


def delete_device(token: str) -> None:
    with _lock:
        con = connect()
        try:
            con.execute("DELETE FROM push_devices WHERE token = ?", (token,))
            con.execute("DELETE FROM push_sent WHERE token = ?", (token,))
            con.commit()
        finally:
            con.close()


def list_devices() -> List[Dict[str, Any]]:
    con = connect()
    try:
        rows = con.execute("SELECT * FROM push_devices").fetchall()
    finally:
        con.close()
    out = []
    for r in rows:
        d = dict(r)
        try:
            d["places"] = json.loads(d.get("places") or "[]")
        except ValueError:
            d["places"] = []
        out.append(d)
    return out


def sent_ids(token: str) -> set:
    con = connect()
    try:
        rows = con.execute("SELECT alert_id FROM push_sent WHERE token = ?", (token,)).fetchall()
    finally:
        con.close()
    return {r["alert_id"] for r in rows}


def mark_sent(token: str, alert_id: str) -> None:
    with _lock:
        con = connect()
        try:
            con.execute(
                "INSERT INTO push_sent (token, alert_id, sent_at) VALUES (?, ?, ?) "
                "ON CONFLICT (token, alert_id) DO NOTHING",
                (token, alert_id, _now()),
            )
            con.commit()
        finally:
            con.close()


def prune(sent_older_than_days: int = 14, devices_older_than_days: int = 60) -> None:
    """Forget old sent records and phones that have not checked in for months."""
    now = datetime.now(timezone.utc)
    s_cut = (now - timedelta(days=sent_older_than_days)).isoformat(timespec="seconds")
    d_cut = (now - timedelta(days=devices_older_than_days)).isoformat(timespec="seconds")
    with _lock:
        con = connect()
        try:
            con.execute("DELETE FROM push_sent WHERE sent_at < ?", (s_cut,))
            con.execute("DELETE FROM push_devices WHERE updated_at < ?", (d_cut,))
            con.commit()
        finally:
            con.close()


def counts() -> Dict[str, int]:
    con = connect()
    try:
        d = con.execute("SELECT COUNT(*) AS n FROM push_devices").fetchone()["n"]
        s = con.execute("SELECT COUNT(*) AS n FROM push_sent").fetchone()["n"]
    finally:
        con.close()
    return {"devices": int(d), "sent_records": int(s)}
