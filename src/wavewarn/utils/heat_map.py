"""Satellite ground-heat map around a place.

Uses NASA's MODIS land surface temperature (LST): how hot the ground,
roofs and roads get in the early afternoon, about 1 km per pixel. It is
served free, with no key, as map tiles by NASA GIBS. Each tile is a
paletted PNG whose palette index maps straight to a temperature (GIBS
colour map "MODIS_Land_Surface_Temp": index 25 = 213.8 K, +0.6 K per step).

We read the 8-day composite (fewer cloud gaps than a single day), Aqua
first (passes about 1:30 PM local, the hot part of the day), then Terra
(about 10:30 AM). Cloudy pixels have no value and are left out.

The answer is a small grid of cells around the place with the ground
temperature in degrees C, plus the hottest and coolest cells, so the app can
draw "hot spots" and "cool spots" on a map. Ground temperature is not air
temperature: dark roofs and roads run far hotter than the air, parks and
water cooler. That difference is the point of the map.
"""

from __future__ import annotations

import io
import math
import threading
import time
from typing import Any, Dict, List, Optional, Tuple

import httpx

ZOOM = 7  # GIBS serves these layers up to GoogleMapsCompatible_Level7
LAYERS = [
    ("MODIS_Aqua_L3_Land_Surface_Temp_8Day_Day", "about 1:30 PM"),
    ("MODIS_Terra_L3_Land_Surface_Temp_8Day_Day", "about 10:30 AM"),
]
URL = ("https://gibs.earthdata.nasa.gov/wmts/epsg3857/best/{layer}/default/default/"
       "GoogleMapsCompatible_Level7/{z}/{y}/{x}.png")
CACHE_S = 12 * 3600
_tiles: Dict[Tuple[str, int, int], Tuple[float, Optional[List[List[int]]]]] = {}
_lock = threading.Lock()


def index_to_c(i: int) -> Optional[float]:
    """GIBS MODIS_Land_Surface_Temp palette index to degrees C (None = no data)."""
    if i <= 0 or i > 252:
        return None
    if i == 252:
        k = 351.0
    else:
        k = 213.8 + (i - 25) * 0.6 + 0.3
    return round(k - 273.15, 1)


def _tile_xy(lat: float, lon: float, z: int = ZOOM) -> Tuple[float, float]:
    n = 2 ** z
    x = (lon + 180.0) / 360.0 * n
    lat = max(-85.0, min(85.0, lat))
    y = (1 - math.asinh(math.tan(math.radians(lat))) / math.pi) / 2 * n
    return x, y


def _pixel_ll(px: float, py: float, z: int = ZOOM) -> Tuple[float, float]:
    n = 2 ** z * 256
    lon = px / n * 360.0 - 180.0
    lat = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * py / n))))
    return lat, lon


def _decode(png: bytes) -> Optional[List[List[int]]]:
    from PIL import Image  # pillow

    im = Image.open(io.BytesIO(png))
    if im.mode != "P":
        return None
    w, h = im.size
    data = list(im.getdata())
    return [data[r * w:(r + 1) * w] for r in range(h)]


def _tile(c: httpx.Client, layer: str, x: int, y: int) -> Optional[List[List[int]]]:
    key = (layer, x, y)
    now = time.time()
    with _lock:
        hit = _tiles.get(key)
        if hit and now - hit[0] < CACHE_S:
            return hit[1]
    r = c.get(URL.format(layer=layer, z=ZOOM, x=x, y=y))
    r.raise_for_status()
    px = _decode(r.content)
    with _lock:
        _tiles[key] = (now, px)
        if len(_tiles) > 400:
            for k in sorted(_tiles, key=lambda k: _tiles[k][0])[:100]:
                _tiles.pop(k, None)
    return px


def grid(lat: float, lon: float, radius_km: float = 8.0,
         client: Optional[httpx.Client] = None) -> Dict[str, Any]:
    """Ground temperature cells (about 1.2 km) within radius_km of the place."""
    own = client is None
    c = client or httpx.Client(timeout=httpx.Timeout(15.0, connect=5.0),
                               headers={"User-Agent": "WaveWarn/1.0 (heat safety app)"})
    cx, cy = _tile_xy(lat, lon)
    cpx, cpy = cx * 256, cy * 256
    # pixels per km at this latitude
    ppk = 256 * 2 ** ZOOM / (40075.0 * math.cos(math.radians(lat)))
    span = max(1, int(math.ceil(radius_km * ppk)))
    try:
        for layer, when in LAYERS:
            cells: List[Dict[str, Any]] = []
            for py in range(int(cpy) - span, int(cpy) + span + 1):
                for px in range(int(cpx) - span, int(cpx) + span + 1):
                    tx, ty = px // 256, py // 256
                    t = _tile(c, layer, tx, ty)
                    if not t:
                        continue
                    v = index_to_c(t[py % 256][px % 256])
                    if v is None:
                        continue
                    clat, clon = _pixel_ll(px + 0.5, py + 0.5)
                    lat0, lon0 = _pixel_ll(px, py)
                    lat1, lon1 = _pixel_ll(px + 1, py + 1)
                    d = _km(lat, lon, clat, clon)
                    if d > radius_km * 1.15:
                        continue
                    cells.append({"lat": round(clat, 5), "lon": round(clon, 5),
                                  "south": round(lat1, 5), "north": round(lat0, 5),
                                  "west": round(lon0, 5), "east": round(lon1, 5),
                                  "c": v, "km": round(d, 1)})
            if len(cells) >= 5:
                return _summary(cells, layer, when)
    finally:
        if own:
            c.close()
    return {"cells": [], "source": "NASA MODIS land surface temperature",
            "note": "No clear satellite view here lately (clouds). Try again in a few days."}


def _summary(cells: List[Dict[str, Any]], layer: str, when: str) -> Dict[str, Any]:
    vals = sorted(x["c"] for x in cells)
    lo, hi = vals[0], vals[-1]
    mid = vals[len(vals) // 2]
    here = min(cells, key=lambda x: x["km"])
    for x in cells:
        x["rel"] = round((x["c"] - lo) / (hi - lo), 2) if hi > lo else 0.5
    hot = sorted(cells, key=lambda x: -x["c"])[:3]
    cool = sorted(cells, key=lambda x: x["c"])[:3]
    diff = round(here["c"] - mid, 1)
    if diff >= 2:
        words = f"Your spot runs about {diff:.0f}° hotter than the area around it."
    elif diff <= -2:
        words = f"Your spot runs about {-diff:.0f}° cooler than the area around it."
    else:
        words = "Your spot is about as hot as the area around it."
    return {
        "cells": cells, "min_c": lo, "max_c": hi, "median_c": mid,
        "here_c": here["c"], "here_vs_area_c": diff, "words": words,
        "hottest": hot, "coolest": cool,
        "spread_c": round(hi - lo, 1),
        "layer": layer, "time_of_day": when,
        "source": "NASA MODIS land surface temperature (8-day average, about 1 km)",
        "note": ("Ground temperature, not air temperature: roofs and roads get much "
                 "hotter than the air, parks and water stay cooler."),
    }


def _km(a: float, b: float, c: float, d: float) -> float:
    p = math.pi / 180
    h = (math.sin((c - a) * p / 2) ** 2
         + math.cos(a * p) * math.cos(c * p) * math.sin((d - b) * p / 2) ** 2)
    return 12742 * math.asin(math.sqrt(h))
