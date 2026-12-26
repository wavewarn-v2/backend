"""
Storage for "Watch over someone": the people a carer looks after, their
daily check-ins, and which watch messages have gone out.

Same database as push alerts (push_store.connect: Postgres in
WAVEWARN_DB_URL / WAVEWARN_FORECAST_DB_URL, else SQLite).

No accounts. Whoever creates a watch gets a random carer key; the person
being watched links their own phone with a short invite code and gets their
own elder key. Every call that reads or changes a watch needs one of the
two keys. A watch holds a first name or nickname, one place, an optional
age group or heat limit, the check-in time and the two phones' push tokens.
"""

from __future__ import annotations

import hmac
import json
import secrets
import threading
from datetime import datetime, timedelta, timezone
from typing import Any, Dict, List, Optional

from . import push_store

_lock = threading.Lock()

SCHEMA = [
    """
    CREATE TABLE IF NOT EXISTS watch_people (
        id TEXT PRIMARY KEY,
        carer_key TEXT NOT NULL,
        carer_token TEXT,
        name TEXT NOT NULL,
        place TEXT NOT NULL,
        age TEXT,
        heat_limit_c REAL,
        utc_offset_min INTEGER,
        checkin_hour INTEGER,
        wait_hours INTEGER,
        every_day INTEGER,
        mode TEXT,
        invite_code TEXT,
        invite_expires TEXT,
        elder_key TEXT,
        elder_token TEXT,
        created_at TEXT,
        updated_at TEXT
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS watch_checkins (
        person_id TEXT NOT NULL,
        date TEXT NOT NULL,
        status TEXT NOT NULL,
        at TEXT NOT NULL,
        PRIMARY KEY (person_id, date)
    )
    """,
    """
    CREATE TABLE IF NOT EXISTS watch_sent (
        person_id TEXT NOT NULL,
        msg_id TEXT NOT NULL,
        sent_at TEXT NOT NULL,
        PRIMARY KEY (person_id, msg_id)
    )
    """,
]

MODES = ("app", "call")       # app: they reply in WaveWarn; call: carer is reminded to call
AGES = ("child", "adult", "middle", "older")
CODE_ALPHABET = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # no 0/O, 1/I/L
INVITE_DAYS = 7
MAX_PER_CARER = 10


def connect():
    con = push_store.connect()
    for stmt in SCHEMA:
        con.execute(stmt)
    con.commit()
    return con


def _now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="seconds")


def _code() -> str:
    return "".join(secrets.choice(CODE_ALPHABET) for _ in range(6))


def _row(r) -> Dict[str, Any]:
    d = dict(r)
    try:
        d["place"] = json.loads(d.get("place") or "{}")
    except ValueError:
        d["place"] = {}
    d["every_day"] = bool(d.get("every_day"))
    return d


def public(p: Dict[str, Any]) -> Dict[str, Any]:
    """What the carer's app may see: no keys, no tokens."""
    return {
        "id": p["id"], "name": p["name"], "place": p["place"], "age": p.get("age"),
        "heat_limit_c": p.get("heat_limit_c"), "checkin_hour": p.get("checkin_hour"),
        "wait_hours": p.get("wait_hours"), "every_day": p.get("every_day"),
        "mode": p.get("mode"), "utc_offset_min": p.get("utc_offset_min"),
        "linked": bool(p.get("elder_key")),
        "invite_code": None if p.get("elder_key") else p.get("invite_code"),
        "invite_expires": None if p.get("elder_key") else p.get("invite_expires"),
    }


def create(*, name: str, place: Dict[str, Any], carer_token: Optional[str], age: Optional[str],
           heat_limit_c: Optional[float], utc_offset_min: int, checkin_hour: int,
           wait_hours: int, every_day: bool, mode: str) -> Dict[str, Any]:
    pid = secrets.token_urlsafe(9)
    key = secrets.token_urlsafe(24)
    code = _code() if mode == "app" else None
    expires = (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS)).isoformat(
        timespec="seconds") if code else None
    with _lock:
        con = connect()
        try:
            if carer_token:
                n = con.execute("SELECT COUNT(*) AS n FROM watch_people WHERE carer_token = ?",
                                (carer_token,)).fetchone()["n"]
                if int(n) >= MAX_PER_CARER:
                    raise ValueError(f"At most {MAX_PER_CARER} people per phone.")
            con.execute(
                "INSERT INTO watch_people (id, carer_key, carer_token, name, place, age, "
                "heat_limit_c, utc_offset_min, checkin_hour, wait_hours, every_day, mode, "
                "invite_code, invite_expires, elder_key, elder_token, created_at, updated_at) "
                "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, NULL, NULL, ?, ?)",
                (pid, key, carer_token, name, json.dumps(place), age, heat_limit_c,
                 int(utc_offset_min), int(checkin_hour), int(wait_hours), int(bool(every_day)),
                 mode, code, expires, _now(), _now()),
            )
            con.commit()
        finally:
            con.close()
    p = get(pid)
    return {"carer_key": key, **public(p)}


def get(pid: str) -> Optional[Dict[str, Any]]:
    con = connect()
    try:
        r = con.execute("SELECT * FROM watch_people WHERE id = ?", (pid,)).fetchone()
    finally:
        con.close()
    return _row(r) if r else None


def check_key(p: Optional[Dict[str, Any]], key: Optional[str], who: str) -> bool:
    if not p or not key:
        return False
    want = p.get("carer_key" if who == "carer" else "elder_key")
    return bool(want) and hmac.compare_digest(str(want), str(key))


FIELDS = ("name", "place", "age", "heat_limit_c", "utc_offset_min", "checkin_hour",
          "wait_hours", "every_day", "mode", "carer_token")


def update(pid: str, **changes: Any) -> Dict[str, Any]:
    sets, vals = [], []
    for k, v in changes.items():
        if k not in FIELDS or v is None:
            continue
        if k == "place":
            v = json.dumps(v)
        if k == "every_day":
            v = int(bool(v))
        sets.append(f"{k} = ?")
        vals.append(v)
    if changes.get("mode") == "app":
        p = get(pid)
        if p and not p.get("elder_key") and not p.get("invite_code"):
            sets += ["invite_code = ?", "invite_expires = ?"]
            vals += [_code(), (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS))
                     .isoformat(timespec="seconds")]
    if sets:
        with _lock:
            con = connect()
            try:
                con.execute(f"UPDATE watch_people SET {', '.join(sets)}, updated_at = ? WHERE id = ?",
                            (*vals, _now(), pid))
                con.commit()
            finally:
                con.close()
    return get(pid)


def new_invite(pid: str) -> Dict[str, Any]:
    """A fresh code; unlinks the old phone so a lost phone can be replaced."""
    with _lock:
        con = connect()
        try:
            con.execute(
                "UPDATE watch_people SET invite_code = ?, invite_expires = ?, elder_key = NULL, "
                "elder_token = NULL, mode = 'app', updated_at = ? WHERE id = ?",
                (_code(), (datetime.now(timezone.utc) + timedelta(days=INVITE_DAYS))
                 .isoformat(timespec="seconds"), _now(), pid))
            con.commit()
        finally:
            con.close()
    return get(pid)


def join(code: str, elder_token: Optional[str], utc_offset_min: Optional[int]) -> Optional[Dict[str, Any]]:
    """Link the watched person's phone. Returns the watch with its new elder key."""
    code = (code or "").strip().upper().replace(" ", "").replace("-", "")
    if len(code) != 6:
        return None
    key = secrets.token_urlsafe(24)
    with _lock:
        con = connect()
        try:
            r = con.execute("SELECT * FROM watch_people WHERE invite_code = ?", (code,)).fetchone()
            if not r:
                return None
            p = _row(r)
            if (p.get("invite_expires") or "") < _now():
                return None
            off = p.get("utc_offset_min") if utc_offset_min is None else int(utc_offset_min)
            con.execute(
                "UPDATE watch_people SET elder_key = ?, elder_token = ?, invite_code = NULL, "
                "invite_expires = NULL, utc_offset_min = ?, mode = 'app', updated_at = ? "
                "WHERE id = ?", (key, elder_token, off, _now(), p["id"]))
            con.commit()
        finally:
            con.close()
    p = get(p["id"])
    p["elder_key_new"] = key
    return p


def set_elder_token(pid: str, token: Optional[str]) -> None:
    with _lock:
        con = connect()
        try:
            con.execute("UPDATE watch_people SET elder_token = ?, updated_at = ? WHERE id = ?",
                        (token, _now(), pid))
            con.commit()
        finally:
            con.close()


def unlink_elder(pid: str) -> None:
    with _lock:
        con = connect()
        try:
            con.execute("UPDATE watch_people SET elder_key = NULL, elder_token = NULL, "
                        "mode = 'call', updated_at = ? WHERE id = ?", (_now(), pid))
            con.commit()
        finally:
            con.close()


def delete(pid: str) -> None:
    with _lock:
        con = connect()
        try:
            for t, col in (("watch_people", "id"), ("watch_checkins", "person_id"),
                           ("watch_sent", "person_id")):
                con.execute(f"DELETE FROM {t} WHERE {col} = ?", (pid,))
            con.commit()
        finally:
            con.close()


def list_all() -> List[Dict[str, Any]]:
    con = connect()
    try:
        rows = con.execute("SELECT * FROM watch_people").fetchall()
    finally:
        con.close()
    return [_row(r) for r in rows]


def list_for_carer(token: str) -> List[Dict[str, Any]]:
    con = connect()
    try:
        rows = con.execute("SELECT * FROM watch_people WHERE carer_token = ?", (token,)).fetchall()
    finally:
        con.close()
    return [_row(r) for r in rows]


def checkin(pid: str, date: str, status: str) -> None:
    """Record today's reply. 'help' always wins over 'ok' for the same day."""
    with _lock:
        con = connect()
        try:
            r = con.execute("SELECT status FROM watch_checkins WHERE person_id = ? AND date = ?",
                            (pid, date)).fetchone()
            if r and r["status"] == "help" and status == "ok":
                status = "help_then_ok"
            con.execute(
                "INSERT INTO watch_checkins (person_id, date, status, at) VALUES (?, ?, ?, ?) "
                "ON CONFLICT (person_id, date) DO UPDATE SET status = excluded.status, at = excluded.at",
                (pid, date, status, _now()))
            con.commit()
        finally:
            con.close()


def checkins(pid: str, days: int = 7) -> List[Dict[str, Any]]:
    con = connect()
    try:
        rows = con.execute("SELECT date, status, at FROM watch_checkins WHERE person_id = ? "
                           "ORDER BY date DESC", (pid,)).fetchall()
    finally:
        con.close()
    return [dict(r) for r in rows][:days]


def checkin_on(pid: str, date: str) -> Optional[Dict[str, Any]]:
    con = connect()
    try:
        r = con.execute("SELECT date, status, at FROM watch_checkins WHERE person_id = ? AND date = ?",
                        (pid, date)).fetchone()
    finally:
        con.close()
    return dict(r) if r else None


def was_sent(pid: str, msg_id: str) -> bool:
    con = connect()
    try:
        r = con.execute("SELECT 1 AS x FROM watch_sent WHERE person_id = ? AND msg_id = ?",
                        (pid, msg_id)).fetchone()
    finally:
        con.close()
    return r is not None


def mark_sent(pid: str, msg_id: str) -> None:
    with _lock:
        con = connect()
        try:
            con.execute("INSERT INTO watch_sent (person_id, msg_id, sent_at) VALUES (?, ?, ?) "
                        "ON CONFLICT (person_id, msg_id) DO NOTHING", (pid, msg_id, _now()))
            con.commit()
        finally:
            con.close()


def prune(days: int = 30) -> None:
    cut = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat(timespec="seconds")
    cut_date = cut[:10]
    with _lock:
        con = connect()
        try:
            con.execute("DELETE FROM watch_sent WHERE sent_at < ?", (cut,))
            con.execute("DELETE FROM watch_checkins WHERE date < ?", (cut_date,))
            con.commit()
        finally:
            con.close()
