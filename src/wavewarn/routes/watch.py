"""
Watch over someone (heatwave/watch.py).

Carer's phone:
  POST   /watch/people                 add a person (returns carer_key and, for mode app, an invite code)
  POST   /watch/people/status          several people at once ([{id, key}])
  GET    /watch/people/{id}?key=       one person: today's risk, today's check-in, last 7 days
  PATCH  /watch/people/{id}            change name, place, time, mode... (key in body)
  DELETE /watch/people/{id}?key=       stop watching and delete everything
  POST   /watch/people/{id}/invite     new invite code (unlinks the old phone)

Watched person's phone:
  POST   /watch/join                   link with the invite code (returns elder_key)
  GET    /watch/me/{id}?key=           today's risk and whether they checked in
  POST   /watch/checkin                "I'm okay" or "I need help"
  POST   /watch/me/{id}/token          new push token for this phone
  POST   /watch/me/{id}/leave          unlink this phone

Shared:
  GET    /watch/levels                 what Yellow / Orange / Red mean and what to do
"""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel, Field, field_validator

from ..heatwave import actions, watch
from ..utils import fcm, watch_store

router = APIRouter(prefix="/watch", tags=["watch"])


class Place(BaseModel):
    name: Optional[str] = Field(None, max_length=60)
    lat: float = Field(..., ge=-90, le=90)
    lon: float = Field(..., ge=-180, le=180)
    country_code: Optional[str] = Field(None, max_length=2)

    @field_validator("lat", "lon")
    @classmethod
    def _about_1km(cls, v: float) -> float:
        # Keep only the town, not the house: about 1 km is enough for weather.
        return round(v, 2)


class NewPerson(BaseModel):
    name: str = Field(..., min_length=1, max_length=40)
    place: Place
    carer_token: Optional[str] = Field(None, min_length=20, max_length=4096)
    age: Optional[str] = Field("older", pattern="^(child|adult|middle|older)$")
    heat_limit_c: Optional[float] = Field(None, ge=25, le=50)
    utc_offset_min: int = Field(330, ge=-720, le=840)
    checkin_hour: int = Field(9, ge=6, le=14)
    wait_hours: int = Field(2, ge=1, le=6)
    every_day: bool = True
    mode: str = Field("app", pattern="^(app|call)$")


class Change(BaseModel):
    key: str
    name: Optional[str] = Field(None, min_length=1, max_length=40)
    place: Optional[Place] = None
    carer_token: Optional[str] = Field(None, min_length=20, max_length=4096)
    age: Optional[str] = Field(None, pattern="^(child|adult|middle|older)$")
    heat_limit_c: Optional[float] = Field(None, ge=25, le=50)
    utc_offset_min: Optional[int] = Field(None, ge=-720, le=840)
    checkin_hour: Optional[int] = Field(None, ge=6, le=14)
    wait_hours: Optional[int] = Field(None, ge=1, le=6)
    every_day: Optional[bool] = None
    mode: Optional[str] = Field(None, pattern="^(app|call)$")


class Key(BaseModel):
    key: str


class Join(BaseModel):
    code: str = Field(..., min_length=6, max_length=12)
    token: Optional[str] = Field(None, min_length=20, max_length=4096)
    utc_offset_min: Optional[int] = Field(None, ge=-720, le=840)


class CheckIn(BaseModel):
    id: str
    key: str
    status: str = Field("ok", pattern="^(ok|help)$")


class Token(BaseModel):
    key: str
    token: Optional[str] = Field(None, min_length=20, max_length=4096)


def _carer(pid: str, key: Optional[str]) -> Dict[str, Any]:
    p = watch_store.get(pid)
    if not watch_store.check_key(p, key, "carer"):
        raise HTTPException(status_code=404, detail="Not found.")
    return p


def _elder(pid: str, key: Optional[str]) -> Dict[str, Any]:
    p = watch_store.get(pid)
    if not watch_store.check_key(p, key, "elder"):
        raise HTTPException(status_code=404, detail="Not found.")
    return p


def _today(p: Dict[str, Any]) -> str:
    return watch.local_now(p.get("utc_offset_min"), datetime.now(timezone.utc)).date().isoformat()


def _risk(p: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    try:
        return watch._default_risk(p)
    except Exception:
        return None


def _status(p: Dict[str, Any], with_risk: bool = True) -> Dict[str, Any]:
    date = _today(p)
    ci = watch_store.checkin_on(p["id"], date)
    out = {**watch_store.public(p), "date": date, "today_checkin": ci,
           "history": watch_store.checkins(p["id"])}
    if with_risk:
        out["today"] = _risk(p)
    return out


@router.get("/levels")
def levels(country_code: Optional[str] = Query(None, max_length=2)):
    return actions.guide(country_code)


@router.post("/people")
def add_person(body: NewPerson):
    try:
        p = watch_store.create(name=body.name.strip(), place=body.place.model_dump(),
                               carer_token=body.carer_token, age=body.age,
                               heat_limit_c=body.heat_limit_c, utc_offset_min=body.utc_offset_min,
                               checkin_hour=body.checkin_hour, wait_hours=body.wait_hours,
                               every_day=body.every_day, mode=body.mode)
    except ValueError as e:
        raise HTTPException(status_code=409, detail=str(e))
    return {"ok": True, "person": p, "carer_key": p["carer_key"],
            "push_ready": fcm.configured()}


@router.get("/people/{pid}")
def get_person(pid: str, key: str = Query(...), risk: bool = Query(True)):
    return _status(_carer(pid, key), with_risk=risk)


@router.patch("/people/{pid}")
def change_person(pid: str, body: Change):
    _carer(pid, body.key)
    ch = body.model_dump(exclude={"key"})
    if body.place:
        ch["place"] = body.place.model_dump()
    p = watch_store.update(pid, **ch)
    return {"ok": True, "person": watch_store.public(p)}


@router.delete("/people/{pid}")
def delete_person(pid: str, key: str = Query(...)):
    _carer(pid, key)
    watch_store.delete(pid)
    return {"ok": True}


@router.post("/people/{pid}/invite")
def new_invite(pid: str, body: Key):
    _carer(pid, body.key)
    p = watch_store.new_invite(pid)
    return {"ok": True, "person": watch_store.public(p)}


@router.post("/join")
def join(body: Join):
    p = watch_store.join(body.code, body.token, body.utc_offset_min)
    if not p:
        raise HTTPException(status_code=404, detail="That code is wrong or has expired. "
                                                    "Ask for a new one.")
    key = p.pop("elder_key_new")
    if fcm.configured() and p.get("carer_token"):
        try:
            fcm.send(p["carer_token"], f"{p['name']} is linked",
                     f"{p['name']}'s phone is now linked. They'll get a check-in at "
                     f"{watch._h(int(p.get('checkin_hour') or 9))}.",
                     {"kind": "watch", "watch_id": p["id"], "action": "linked"})
        except Exception:
            pass
    return {"ok": True, "id": p["id"], "key": key, "name": p["name"],
            "checkin_hour": p.get("checkin_hour"), "place": p.get("place")}


@router.get("/me/{pid}")
def me(pid: str, key: str = Query(...)):
    p = _elder(pid, key)
    s = _status(p)
    return {"id": p["id"], "name": p["name"], "place": p["place"], "date": s["date"],
            "checkin_hour": p.get("checkin_hour"), "today_checkin": s["today_checkin"],
            "today": s.get("today")}


@router.post("/checkin")
def checkin(body: CheckIn):
    p = _elder(body.id, body.key)
    now = datetime.now(timezone.utc)
    local = watch.local_now(p.get("utc_offset_min"), now)
    date = local.date().isoformat()
    watch_store.checkin(p["id"], date, body.status)
    told = False
    msg = watch.reply_message(p, body.status, local)
    # Tell the carer: always for help; for "okay" only after a missed-reply
    # alert, or on a risky day, so ordinary days stay quiet.
    worry = watch_store.was_sent(p["id"], f"miss|{date}") or watch_store.was_sent(p["id"], f"call|{date}")
    risky = False
    if body.status == "ok" and not worry:
        r = _risk(p)
        risky = bool(r and r["level"] != "green")
    if msg and p.get("carer_token") and fcm.configured() and (body.status == "help" or worry or risky):
        try:
            told = fcm.send(p["carer_token"], msg[0], msg[1],
                            {"kind": "watch", "watch_id": p["id"], "action": body.status,
                             "date": date}, high=msg[2]) == "ok"
        except Exception:
            told = False
    return {"ok": True, "date": date, "status": body.status, "family_told": told}


@router.post("/me/{pid}/token")
def elder_token(pid: str, body: Token):
    _elder(pid, body.key)
    watch_store.set_elder_token(pid, body.token)
    return {"ok": True}


@router.post("/me/{pid}/leave")
def leave(pid: str, body: Key):
    _elder(pid, body.key)
    watch_store.unlink_elder(pid)
    return {"ok": True}


class Many(BaseModel):
    people: List[Dict[str, str]] = Field(default_factory=list, max_length=watch_store.MAX_PER_CARER)
    risk: bool = True


@router.post("/people/status")
def many(body: Many):
    """Status for several people at once: [{id, key}, ...]. Unknown ones are skipped."""
    out = []
    for item in body.people:
        p = watch_store.get(item.get("id") or "")
        if watch_store.check_key(p, item.get("key"), "carer"):
            out.append(_status(p, with_risk=body.risk))
    return {"people": out}
