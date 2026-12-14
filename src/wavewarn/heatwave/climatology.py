# src/wavewarn/heatwave/climatology.py
"""
Local climate normals for heatwave rules.

Normals are the 1981-2010 mean daily maximum and minimum temperature for each
day of the year at a point, from the Open-Meteo historical archive (ERA5
reanalysis, ~25 km). Each day-of-year value is smoothed over a +/-7 day window.
We also keep the 90th percentile of daily maximum in the same window for the
percentile rule used outside India.

Caveat: reanalysis normals can differ from IMD station normals by about
1-2 C, which matters against a 4.5 C threshold. Results must be backtested
against heatwaves IMD actually declared.

Normals change slowly, so they are fetched once per ~0.25 degree cell and
cached on disk (and in memory). Cells for major Indian cities ship with the
backend in data/normals_bundle.json.gz (built by wavewarn.tools.build_normals)
so they never need the API. If a fetch fails, the nearest bundled cell within
NEAREST_BUNDLE_MAX_DEG is used instead. A failed fetch returns None; callers must
then fall back and say so. It never raises.
"""
from __future__ import annotations

import json
import os
import threading
import time
from dataclasses import dataclass
from datetime import date
from pathlib import Path
from typing import Dict, List, Optional, Sequence

import gzip
from ..utils import openmeteo_gate

import httpx

ARCHIVE_URL = "https://archive-api.open-meteo.com/v1/archive"
# Paid Open-Meteo plans use a separate host and an apikey parameter.
CUSTOMER_ARCHIVE_URL = "https://customer-archive-api.open-meteo.com/v1/archive"
BUNDLE_PATH = Path(__file__).resolve().parent.parent / "data" / "normals_bundle.json.gz"
NEAREST_BUNDLE_MAX_DEG = 0.3  # about one grid cell
# When the place itself cannot be fetched, a bundled city this close is used
# instead (about 150 km): better than no normals at all.
FALLBACK_BUNDLE_MAX_DEG = float(os.getenv("NORMALS_FALLBACK_MAX_DEG", "1.5"))
BASE_START = "1981-01-01"
BASE_END = "2010-12-31"
BASE_PERIOD = "1981-2010"
WINDOW_DAYS = 7
CELL_DEG = 0.25
CACHE_VERSION = 1

_mem: Dict[str, "Normals"] = {}
_lock = threading.Lock()


@dataclass(frozen=True)
class DayNormal:
    tmax_mean_c: float
    tmin_mean_c: float
    tmax_p90_c: float
    samples: int


@dataclass(frozen=True)
class Normals:
    latitude: float
    longitude: float
    source: str
    base_period: str
    by_doy: Dict[int, DayNormal]  # 1..365 (29 Feb folded into 28 Feb)

    def for_date(self, iso_date: str) -> Optional[DayNormal]:
        try:
            d = date.fromisoformat(iso_date[:10])
        except ValueError:
            return None
        return self.by_doy.get(_doy(d))


def _doy(d: date) -> int:
    """Day of year on a 365-day calendar (29 Feb counts as 28 Feb)."""
    n = d.timetuple().tm_yday
    is_leap = d.year % 4 == 0 and (d.year % 100 != 0 or d.year % 400 == 0)
    if is_leap and n >= 60:
        n -= 1
    return n


def _percentile(values: List[float], p: float) -> float:
    s = sorted(values)
    if len(s) == 1:
        return s[0]
    k = (len(s) - 1) * p
    lo = int(k)
    hi = min(lo + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def compute_normals(
    dates: Sequence[str],
    tmax: Sequence[Optional[float]],
    tmin: Sequence[Optional[float]],
    *,
    latitude: float,
    longitude: float,
    source: str = "open-meteo-archive-era5",
    window_days: int = WINDOW_DAYS,
) -> Optional[Normals]:
    """Smoothed day-of-year normals from a daily series. None if too little data."""
    max_by_doy: Dict[int, List[float]] = {i: [] for i in range(1, 366)}
    min_by_doy: Dict[int, List[float]] = {i: [] for i in range(1, 366)}
    for ds, hi, lo in zip(dates, tmax, tmin):
        try:
            n = _doy(date.fromisoformat(str(ds)[:10]))
        except ValueError:
            continue
        if hi is not None:
            max_by_doy[n].append(float(hi))
        if lo is not None:
            min_by_doy[n].append(float(lo))

    by_doy: Dict[int, DayNormal] = {}
    for n in range(1, 366):
        win_max: List[float] = []
        win_min: List[float] = []
        for off in range(-window_days, window_days + 1):
            k = (n - 1 + off) % 365 + 1
            win_max.extend(max_by_doy[k])
            win_min.extend(min_by_doy[k])
        if len(win_max) < 30 or len(win_min) < 30:
            continue
        by_doy[n] = DayNormal(
            tmax_mean_c=round(sum(win_max) / len(win_max), 2),
            tmin_mean_c=round(sum(win_min) / len(win_min), 2),
            tmax_p90_c=round(_percentile(win_max, 0.9), 2),
            samples=len(win_max),
        )
    if len(by_doy) < 300:
        return None
    return Normals(latitude, longitude, source, BASE_PERIOD, by_doy)


def _cell(lat: float, lon: float) -> tuple[float, float]:
    return (
        round(round(lat / CELL_DEG) * CELL_DEG, 2),
        round(round(lon / CELL_DEG) * CELL_DEG, 2),
    )


def _cache_dir() -> Path:
    root = os.getenv("WAVEWARN_CACHE_DIR") or str(Path.home() / ".wavewarn_cache")
    return Path(root) / "normals"


def _to_json(n: Normals) -> dict:
    return {
        "version": CACHE_VERSION,
        "latitude": n.latitude,
        "longitude": n.longitude,
        "source": n.source,
        "base_period": n.base_period,
        "by_doy": {
            str(k): [v.tmax_mean_c, v.tmin_mean_c, v.tmax_p90_c, v.samples]
            for k, v in n.by_doy.items()
        },
    }


def _from_json(js: dict) -> Optional[Normals]:
    if js.get("version") != CACHE_VERSION:
        return None
    return Normals(
        latitude=js["latitude"],
        longitude=js["longitude"],
        source=js["source"],
        base_period=js["base_period"],
        by_doy={
            int(k): DayNormal(v[0], v[1], v[2], int(v[3]))
            for k, v in js["by_doy"].items()
        },
    )


# Open-Meteo's free tier counts a 30-year, 2-variable request as roughly 150
# "calls" against a limit of 600 a minute, 5,000 an hour and 10,000 a day, so
# only about 4 new places a minute can be fetched. After a failure (usually
# 429 Too Many Requests) the place is not retried for FAIL_COOLDOWN_S.
FAIL_COOLDOWN_S = 120.0
_failed: Dict[str, float] = {}
# Set when Open-Meteo reported its daily limit (build script stops then).
last_rate_limit_daily = False


class RateLimited(Exception):
    def __init__(self, retry_after: float, daily: bool = False):
        what = "daily limit reached" if daily else f"retry after {retry_after:.0f}s"
        super().__init__(f"Open-Meteo rate limit, {what}")
        self.retry_after = retry_after
        self.daily = daily


_bundle: Optional[Dict[str, Normals]] = None


def load_bundle(path: Optional[Path] = None) -> Dict[str, Normals]:
    """Bundled normals keyed like the disk cache ("lat_lon"). Empty if missing."""
    global _bundle
    if _bundle is not None and path is None:
        return _bundle
    out: Dict[str, Normals] = {}
    try:
        with gzip.open(path or BUNDLE_PATH, "rt", encoding="utf-8") as f:
            raw = json.load(f)
        for key, js in (raw.get("cells") or {}).items():
            n = _from_json(js)
            if n is not None:
                out[key] = n
    except FileNotFoundError:
        pass
    except Exception:
        out = {}
    if path is None:
        _bundle = out
    return out


def write_bundle(cells: Dict[str, Normals], path: Optional[Path] = None) -> Path:
    target = path or BUNDLE_PATH
    target.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "version": CACHE_VERSION,
        "base_period": BASE_PERIOD,
        "cells": {k: _to_json(v) for k, v in sorted(cells.items())},
    }
    with gzip.open(target, "wt", encoding="utf-8") as f:
        json.dump(payload, f, separators=(",", ":"))
    return target


def _nearest_bundled(clat: float, clon: float, max_deg: Optional[float] = None) -> Optional[Normals]:
    best, best_d = None, (FALLBACK_BUNDLE_MAX_DEG if max_deg is None else max_deg)
    for n in load_bundle().values():
        d = max(abs(n.latitude - clat), abs(n.longitude - clon))
        if d <= best_d:
            best, best_d = n, d
    return best


def fetch_archive_daily(lat: float, lon: float, timeout: float = 60.0) -> dict:
    params = {
        "latitude": lat,
        "longitude": lon,
        "start_date": BASE_START,
        "end_date": BASE_END,
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "auto",  # required for daily data
    }
    url = ARCHIVE_URL
    api_key = (os.getenv("OPEN_METEO_API_KEY") or "").strip()
    if api_key:
        url = CUSTOMER_ARCHIVE_URL
        params["apikey"] = api_key
    with httpx.Client(timeout=timeout) as c:
        r = c.get(url, params=params, headers={"Accept": "application/json"})
    if r.status_code == 429:
        openmeteo_gate.note_rate_limited("archive HTTP 429")
        try:
            wait = float(r.headers.get("Retry-After", "61"))
        except ValueError:
            wait = 61.0
        daily = "daily" in r.text.lower()
        raise RateLimited(wait, daily=daily)
    r.raise_for_status()
    return r.json()


def get_normals(
    lat: float,
    lon: float,
    max_wait_s: float = 0.0,
) -> Optional[Normals]:
    """
    Normals for the ~0.25 degree cell around (lat, lon), or None on failure.

    max_wait_s: how long to wait out a rate limit and retry. The API keeps
    the default 0 (never block a user request); batch scripts pass more.
    """
    clat, clon = _cell(lat, lon)
    key = f"{clat:.2f}_{clon:.2f}"
    with _lock:
        if key in _mem:
            return _mem[key]
        failed_at = _failed.get(key)

    bundled = load_bundle().get(key)
    if bundled is not None:
        with _lock:
            _mem[key] = bundled
        return bundled
    if max_wait_s <= 0 and (
        openmeteo_gate.blocked()
        or (failed_at is not None and time.monotonic() - failed_at < FAIL_COOLDOWN_S)
    ):
        return _nearest_bundled(clat, clon)

    path = _cache_dir() / f"{key}.json"
    try:
        if path.exists():
            n = _from_json(json.loads(path.read_text(encoding="utf-8")))
            if n is not None:
                with _lock:
                    _mem[key] = n
                return n
    except Exception:
        pass  # corrupt cache: refetch

    js = None
    waited = 0.0
    while js is None:
        try:
            js = fetch_archive_daily(clat, clon)
        except RateLimited as rl:
            wait = min(rl.retry_after, 120.0)
            if rl.daily or waited + wait > max_wait_s:
                if rl.daily:
                    global last_rate_limit_daily
                    last_rate_limit_daily = True
                break
            time.sleep(wait)
            waited += wait
        except Exception:
            break
    if js is None:
        with _lock:
            _failed[key] = time.monotonic()
        return _nearest_bundled(clat, clon)

    try:
        d = js.get("daily") or {}
        n = compute_normals(
            d.get("time") or [],
            d.get("temperature_2m_max") or [],
            d.get("temperature_2m_min") or [],
            latitude=clat,
            longitude=clon,
        )
    except Exception:
        return None
    if n is None:
        return None

    with _lock:
        _mem[key] = n
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(_to_json(n)), encoding="utf-8")
    except Exception:
        pass  # memory cache still works
    return n
