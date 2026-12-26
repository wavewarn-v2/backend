"""
Nearest cool places: where to get out of the heat, drink water or get help.

Data: OpenStreetMap through the Overpass API (free, worldwide, no key).
Set OVERPASS_URL to use another Overpass server (comma list allowed); the
public mirrors below are tried in turn when one is down or unreachable. Results are cached per
~1 km square for a day, so a city's phones share one request.

Kinds (best for heat first):
  cooling   - official cooling centres and heat shelters
  hospital  - hospitals, clinics and doctors (heatstroke needs fast care)
  water     - drinking water taps and fountains
  indoor    - cool public indoor places: libraries, community centres,
              shopping malls, places of worship open to all
  shade     - parks and gardens with trees
  pharmacy  - ORS and medicines

OpenStreetMap is good in big cities and patchy elsewhere, and opening hours
are often missing, so the app says "check it's open" and lets the person
call or get directions.
"""

from __future__ import annotations

import math
import os
import threading
import time
from typing import Any, Dict, List, Optional

import httpx

DEFAULT_URL = "https://overpass-api.de/api/interpreter"
# overpass-api.de refuses connections from some cloud hosts (Render), so the
# mirrors go first and it is the last resort.
MIRRORS = [
    "https://overpass.private.coffee/api/interpreter",
    "https://overpass.kumi.systems/api/interpreter",
    "https://maps.mail.ru/osm/tools/overpass/api/interpreter",
    DEFAULT_URL,
]


def _urls() -> List[str]:
    own = [u.strip() for u in (os.getenv("OVERPASS_URL") or "").split(",") if u.strip()]
    return own + [u for u in MIRRORS if u not in own]
CACHE_S = 24 * 3600
_cache: Dict[tuple, tuple] = {}
_lock = threading.Lock()

KIND_LABEL = {
    "cooling": "Cooling centre",
    "hospital": "Hospital or clinic",
    "water": "Drinking water",
    "indoor": "Cool indoor place",
    "shade": "Park with shade",
    "pharmacy": "Pharmacy",
}
KIND_RANK = {k: i for i, k in enumerate(KIND_LABEL)}


def _query(lat: float, lon: float, radius_m: int) -> str:
    # A bounding box is far cheaper for Overpass than "around"; distance is
    # worked out (and trimmed) afterwards in parse/fetch.
    dlat = radius_m / 111_320
    dlon = radius_m / (111_320 * max(0.2, math.cos(math.radians(lat))))
    a = f"({lat - dlat:.5f},{lon - dlon:.5f},{lat + dlat:.5f},{lon + dlon:.5f})"
    # One small output per kind, so busy kinds (clinics, pharmacies) can't
    # crowd out the rare ones (cooling centres, water taps).
    return f"""[out:json][timeout:25];
(nwr["amenity"="cooling_centre"]{a}; nwr["social_facility"="cooling_centre"]{a};
 nwr["emergency"="cooling_centre"]{a};); out center tags 20;
nwr["amenity"="hospital"]{a}; out center tags 40;
nw["amenity"~"^(clinic|doctors)$"]{a}; out center tags 30;
(nw["amenity"="drinking_water"]{a};
 nw["drinking_water"="yes"]["amenity"~"^(fountain|water_point)$"]{a};); out center tags 30;
(nw["amenity"~"^(library|community_centre)$"]{a}; nw["shop"="mall"]{a};); out center tags 30;
nwr["leisure"~"^(park|garden)$"]["name"]{a}; out center tags 30;
nw["amenity"="pharmacy"]{a}; out center tags 30;"""


def kind_of(tags: Dict[str, str]) -> Optional[str]:
    if "cooling_centre" in (tags.get("amenity"), tags.get("social_facility"), tags.get("emergency")):
        return "cooling"
    if tags.get("amenity") in ("hospital", "clinic", "doctors") or \
            tags.get("healthcare") in ("hospital", "clinic", "centre"):
        return "hospital"
    if tags.get("amenity") in ("drinking_water", "fountain", "water_point"):
        return "water"
    if tags.get("amenity") in ("library", "community_centre") or tags.get("shop") == "mall":
        return "indoor"
    if tags.get("leisure") in ("park", "garden"):
        return "shade"
    if tags.get("amenity") == "pharmacy":
        return "pharmacy"
    return None


def distance_m(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    h = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(h))


def parse(data: Dict[str, Any], lat: float, lon: float) -> List[Dict[str, Any]]:
    out, seen = [], set()
    for el in data.get("elements") or []:
        tags = el.get("tags") or {}
        kind = kind_of(tags)
        if not kind:
            continue
        plat = el.get("lat", (el.get("center") or {}).get("lat"))
        plon = el.get("lon", (el.get("center") or {}).get("lon"))
        if plat is None or plon is None:
            continue
        name = tags.get("name") or tags.get("name:en") or KIND_LABEL[kind]
        key = (kind, name, round(plat, 4), round(plon, 4))
        if key in seen:
            continue
        seen.add(key)
        out.append({
            "kind": kind,
            "kind_label": KIND_LABEL[kind],
            "name": name[:80],
            "lat": round(float(plat), 6),
            "lon": round(float(plon), 6),
            "distance_m": round(distance_m(lat, lon, plat, plon)),
            "opening_hours": tags.get("opening_hours"),
            "phone": tags.get("phone") or tags.get("contact:phone"),
            "emergency": tags.get("emergency") == "yes" or None,
            "osm": f"https://www.openstreetmap.org/{el.get('type', 'node')}/{el.get('id')}",
        })
    out.sort(key=lambda p: p["distance_m"])
    return out


def pick(places: List[Dict[str, Any]], per_kind: int = 5, kinds: Optional[List[str]] = None) -> List[Dict[str, Any]]:
    """The nearest few of each kind, so one crowded kind (water taps) can't push out hospitals."""
    by: Dict[str, List[Dict[str, Any]]] = {}
    for p in places:
        if kinds and p["kind"] not in kinds:
            continue
        lst = by.setdefault(p["kind"], [])
        if len(lst) < per_kind:
            lst.append(p)
    out = [p for k in KIND_LABEL for p in by.get(k, [])]
    out.sort(key=lambda p: p["distance_m"])
    return out


def fetch(lat: float, lon: float, radius_m: int = 3000,
          client: Optional[httpx.Client] = None) -> List[Dict[str, Any]]:
    key = (round(lat, 2), round(lon, 2), radius_m)
    now = time.time()
    with _lock:
        hit = _cache.get(key)
        if hit and now - hit[0] < CACHE_S:
            return [dict(p, distance_m=round(distance_m(lat, lon, p["lat"], p["lon"])))
                    for p in hit[1]]
    own = client is None
    c = client or httpx.Client(timeout=httpx.Timeout(28.0, connect=5.0), headers={"User-Agent": "WaveWarn/1.0 (heat safety app)"})
    places = None
    last: Optional[Exception] = None
    try:
        for url in _urls():
            try:
                r = c.post(url, data={"data": _query(key[0], key[1], radius_m + 500)})
                r.raise_for_status()
                places = parse(r.json(), lat, lon)
                break
            except Exception as e:  # down, busy (429/504) or unreachable: next mirror
                last = e
    finally:
        if own:
            c.close()
    if places is None:
        raise last or RuntimeError("no Overpass server answered")
    with _lock:
        _cache[key] = (now, places)
        if len(_cache) > 2000:
            for k in sorted(_cache, key=lambda k: _cache[k][0])[:500]:
                _cache.pop(k, None)
    return [p for p in places if p["distance_m"] <= radius_m * 1.5]
