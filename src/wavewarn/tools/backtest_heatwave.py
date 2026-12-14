"""
Backtest WaveWarn's IMD-style heatwave rule against past heatwaves.

For each event the script downloads the daily highs and lows for the dates,
judges every day with the same code the app uses (region type, 1981-2010
normals, IMD thresholds, spells and colours) and reports whether WaveWarn
would have flagged it. "Control" periods (winter, monsoon) should come out
with no heatwave days, so they measure false alarms.

Run from the backend's src folder (needs internet). Normals for each new
place are cached after the first run; Open-Meteo's free limit allows about 4
new places a minute, so the first run waits out the limit and can take
5-10 minutes.

    python -m wavewarn.tools.backtest_heatwave
    python -m wavewarn.tools.backtest_heatwave --source era5
    python -m wavewarn.tools.backtest_heatwave --events my_events.csv

--source forecast (default) uses Open-Meteo's archive of past forecasts,
which is closest to what the app sees (available from 2022). Events before
2022 automatically use ERA5. --source era5 uses ERA5 reanalysis for all.
ERA5 is a 25 km grid average, so it usually reads 1-3 C cooler than a
weather station on the hottest days.

The built-in events are well-reported heatwaves, but their exact dates are
approximate. Check them against IMD's heatwave bulletins
(https://mausam.imd.gov.in) and pass your own list with --events if needed:
CSV columns name,lat,lon,start,end,kind (kind = event or control).
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from dataclasses import dataclass
from typing import Any, Dict, List, Optional

import httpx

from ..heatwave import climatology
from ..heatwave.imd_heatwave import (
    IMD_MIN_DAYS,
    LEVEL_RANK,
    classify_day_imd,
    day_alert_levels,
    find_spells,
)
from ..heatwave.region_type import detect_region_type

ERA5_URL = "https://archive-api.open-meteo.com/v1/archive"
FORECAST_ARCHIVE_URL = "https://historical-forecast-api.open-meteo.com/v1/forecast"
FORECAST_ARCHIVE_FROM = "2022-01-01"


@dataclass
class Case:
    name: str
    lat: float
    lon: float
    start: str
    end: str
    kind: str = "event"  # "event" (expect heatwave) or "control" (expect none)


BUILTIN: List[Case] = [
    # 2024 north and central India heatwave
    Case("Delhi (Safdarjung) May 2024", 28.58, 77.21, "2024-05-17", "2024-05-31"),
    Case("Churu May 2024", 28.30, 74.95, "2024-05-22", "2024-05-31"),
    Case("Phalodi May 2024", 27.13, 72.36, "2024-05-22", "2024-05-29"),
    Case("Banda May 2024", 25.48, 80.33, "2024-05-17", "2024-06-02"),
    Case("Nagpur May 2024", 21.15, 79.09, "2024-05-26", "2024-05-31"),
    # April 2024 east India
    Case("Kolkata Apr 2024", 22.57, 88.36, "2024-04-22", "2024-04-30"),
    Case("Titlagarh Apr 2024", 20.29, 83.15, "2024-04-25", "2024-04-30"),
    # Hills, June 2024
    Case("Shimla Jun 2024", 31.10, 77.17, "2024-06-11", "2024-06-18"),
    # Earlier years
    Case("Delhi May 2022", 28.58, 77.21, "2022-05-13", "2022-05-16"),
    Case("Delhi Jun 2019", 28.58, 77.21, "2019-06-01", "2019-06-12"),
    Case("Churu Jun 2019", 28.30, 74.95, "2019-06-01", "2019-06-10"),
    # Controls: should show no heatwave
    Case("Delhi Jan 2024", 28.58, 77.21, "2024-01-10", "2024-01-20", "control"),
    Case("Delhi Jul 2023", 28.58, 77.21, "2023-07-15", "2023-07-25", "control"),
    Case("Chennai Dec 2023", 13.08, 80.27, "2023-12-01", "2023-12-10", "control"),
    Case("Kolkata Aug 2023", 22.57, 88.36, "2023-08-01", "2023-08-10", "control"),
    Case("Shimla Jan 2024", 31.10, 77.17, "2024-01-10", "2024-01-20", "control"),
    Case("Bengaluru Apr 2023", 12.97, 77.59, "2023-04-10", "2023-04-20", "control"),
]


def load_cases(path: str) -> List[Case]:
    out = []
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            out.append(Case(
                row["name"], float(row["lat"]), float(row["lon"]),
                row["start"], row["end"], (row.get("kind") or "event").strip(),
            ))
    return out


def fetch_daily(case: Case, source: str, client: httpx.Client) -> Dict[str, Any]:
    use_forecast = source == "forecast" and case.start >= FORECAST_ARCHIVE_FROM
    url = FORECAST_ARCHIVE_URL if use_forecast else ERA5_URL
    params = {
        "latitude": case.lat,
        "longitude": case.lon,
        "start_date": case.start,
        "end_date": case.end,
        "daily": "temperature_2m_max,temperature_2m_min",
        "timezone": "auto",
    }
    for attempt in range(4):
        r = client.get(url, params=params)
        if r.status_code != 429:
            break
        print("  (Open-Meteo rate limit: waiting 65 s)", flush=True)
        time.sleep(65)
    r.raise_for_status()
    js = r.json()
    js["_source"] = "forecast-archive" if use_forecast else "era5"
    return js


def judge(case: Case, js: Dict[str, Any]) -> Dict[str, Any]:
    daily = js.get("daily") or {}
    dates = daily.get("time") or []
    highs = daily.get("temperature_2m_max") or []
    lows = daily.get("temperature_2m_min") or []

    region = detect_region_type(case.lat, case.lon, js.get("elevation"))
    # Normals cost ~150 of Open-Meteo's 600 free calls a minute, so wait out
    # the rate limit rather than judge without them.
    normals = climatology.get_normals(case.lat, case.lon, max_wait_s=400)

    days = []
    for d, hi, lo in zip(dates, highs, lows):
        n = normals.for_date(d) if normals else None
        hw = classify_day_imd(
            hi,
            n.tmax_mean_c if n else None,
            region_type=region.region_type,
            tmin=lo,
            normal_min=n.tmin_mean_c if n else None,
        ).to_dict()
        days.append({"date": d, "heatwave": hw, "tmax": hi})

    levels = day_alert_levels(days)
    spells = find_spells(days, IMD_MIN_DAYS)
    hw_days = [d for d in days if d["heatwave"]["status"] in ("heatwave", "severe_heatwave")]
    severe = [d for d in hw_days if d["heatwave"]["status"] == "severe_heatwave"]
    peak_level = max((lv["level"] for lv in levels),
                     key=lambda x: LEVEL_RANK.get(x, -1), default="green")
    deps = [d["heatwave"]["departure_c"] for d in days if d["heatwave"]["departure_c"] is not None]
    highs_ok = [h for h in highs if h is not None]

    flagged = bool(spells) if case.kind == "event" else bool(hw_days)
    if case.kind == "event":
        verdict = "HIT" if spells else ("PARTIAL" if hw_days else "MISS")
        if verdict == "MISS" and normals is None:
            verdict = "NO NORMALS"  # could not judge, not a real miss
    else:
        verdict = "FALSE ALARM" if hw_days else "OK"

    return {
        "name": case.name,
        "kind": case.kind,
        "verdict": verdict,
        "flagged": flagged,
        "source": js.get("_source"),
        "region": region.region_type,
        "elevation_m": region.elevation_m,
        "normals": "yes" if normals else "no",
        "days": len(days),
        "heatwave_days": len(hw_days),
        "severe_days": len(severe),
        "spells": len(spells),
        "peak_level": peak_level,
        "max_tmax_c": round(max(highs_ok), 1) if highs_ok else None,
        "max_departure_c": round(max(deps), 1) if deps else None,
    }


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--source", choices=["forecast", "era5"], default="forecast")
    ap.add_argument("--events", help="CSV of cases (name,lat,lon,start,end,kind)")
    ap.add_argument("--out", default="backtest_results.csv")
    args = ap.parse_args(argv)

    cases = load_cases(args.events) if args.events else BUILTIN
    rows = []
    with httpx.Client(timeout=60.0, headers={"Accept": "application/json"}) as client:
        for case in cases:
            try:
                rows.append(judge(case, fetch_daily(case, args.source, client)))
            except Exception as exc:  # keep going, report the failure
                rows.append({"name": case.name, "kind": case.kind,
                             "verdict": f"ERROR: {type(exc).__name__}: {exc}"})
            r = rows[-1]
            print(f"{r['verdict']:<12} {r['name']:<30} "
                  f"days={r.get('heatwave_days', '-')}/{r.get('days', '-')} "
                  f"severe={r.get('severe_days', '-')} colour={r.get('peak_level', '-')} "
                  f"max={r.get('max_tmax_c', '-')}C dep={r.get('max_departure_c', '-')}C "
                  f"region={r.get('region', '-')} src={r.get('source', '-')}")

    events = [r for r in rows if r["kind"] == "event" and "days" in r
              and r["verdict"] != "NO NORMALS"]
    no_normals = [r for r in rows if r.get("verdict") == "NO NORMALS"]
    controls = [r for r in rows if r["kind"] == "control" and "days" in r]
    hits = sum(r["verdict"] == "HIT" for r in events)
    partial = sum(r["verdict"] == "PARTIAL" for r in events)
    false_alarms = sum(r["verdict"] == "FALSE ALARM" for r in controls)
    print()
    print(f"Heatwaves caught (2+ day spell): {hits}/{len(events)}"
          f"  (+{partial} with only single days)")
    print(f"False alarms in control periods: {false_alarms}/{len(controls)}")
    if no_normals:
        print(f"Skipped {len(no_normals)} event(s) whose normals did not load "
              "(run again later: normals are cached once loaded).")
    errors = [r for r in rows if "days" not in r]
    if errors:
        print(f"Could not run {len(errors)} case(s): check your internet connection.")

    fields = ["name", "kind", "verdict", "flagged", "source", "region",
              "elevation_m", "normals", "days", "heatwave_days", "severe_days",
              "spells", "peak_level", "max_tmax_c", "max_departure_c"]
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        w.writeheader()
        w.writerows(rows)
    print(f"Details written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
