"""
Score logged heatwave forecasts against what actually happened.

Run from the backend's src folder (needs internet), any time; once a week is
plenty:

    python -m wavewarn.tools.verify_forecasts

It reads the same log the backend writes: the Postgres database in
WAVEWARN_FORECAST_DB_URL (e.g. Supabase) when that is set, otherwise the
local SQLite file.

For every logged forecast whose target day has passed (and is at least 2 days
old, so the archive has it), it downloads the observed daily high and low for
that grid cell from Open-Meteo's archive (ERA5), judges the observed day with
the same IMD-style rule, and stores it next to the forecast. Then it prints:

* temperature error (bias and mean absolute error of the daily high) by lead day,
* heatwave-day detection: hits, misses, false alarms, probability of
  detection (POD) and false-alarm ratio (FAR), by lead day,

and writes forecast_scores.csv. Observed values are reanalysis, not station
readings, so they share the grid-data limits seen in the backtest.
"""

from __future__ import annotations

import argparse
import csv
import sys
import time
from collections import defaultdict
from datetime import date, timedelta
from typing import Dict, List, Optional, Tuple

import httpx

from ..heatwave import climatology
from ..heatwave.imd_heatwave import classify_day_imd, classify_day_percentile
from ..utils import forecast_log

ERA5_URL = "https://archive-api.open-meteo.com/v1/archive"
ARCHIVE_DELAY_DAYS = 2
HW = ("heatwave", "severe_heatwave")


def _fetch_observed(client: httpx.Client, lat: float, lon: float,
                    start: str, end: str) -> Dict[str, Tuple[Optional[float], Optional[float]]]:
    params = {"latitude": lat, "longitude": lon, "start_date": start, "end_date": end,
              "daily": "temperature_2m_max,temperature_2m_min", "timezone": "auto"}
    for _ in range(4):
        r = client.get(ERA5_URL, params=params)
        if r.status_code != 429:
            break
        print("  (Open-Meteo rate limit: waiting 65 s)", flush=True)
        time.sleep(65)
    r.raise_for_status()
    d = r.json().get("daily") or {}
    return {t: (hi, lo) for t, hi, lo in zip(d.get("time") or [],
                                             d.get("temperature_2m_max") or [],
                                             d.get("temperature_2m_min") or [])}


def _observed_status(row, hi, lo) -> Optional[str]:
    if hi is None:
        return None
    n = climatology.get_normals(row["cell_lat"], row["cell_lon"], max_wait_s=200)
    nd = n.for_date(row["target_date"]) if n else None
    rule = row["rule"] or ""
    if rule.startswith("imd"):
        return classify_day_imd(hi, nd.tmax_mean_c if nd else None,
                                region_type=row["region_type"] or "plains",
                                tmin=lo, normal_min=nd.tmin_mean_c if nd else None).status
    if rule == "percentile_p90":
        return classify_day_percentile(hi, nd.tmax_mean_c if nd else None,
                                       nd.tmax_p90_c if nd else None).status
    return None


def fill_observations(con, today: Optional[date] = None) -> int:
    today = today or date.today()
    cutoff = (today - timedelta(days=ARCHIVE_DELAY_DAYS)).isoformat()
    pending = con.execute(
        "SELECT * FROM heatwave_forecasts WHERE observed_tmax_c IS NULL "
        "AND target_date <= ? ORDER BY cell_lat, cell_lon, target_date", (cutoff,)
    ).fetchall()
    by_cell = defaultdict(list)
    for r in pending:
        by_cell[(r["cell_lat"], r["cell_lon"])].append(r)
    filled = 0
    with httpx.Client(timeout=60.0, headers={"Accept": "application/json"}) as client:
        for (lat, lon), rows in by_cell.items():
            start = min(r["target_date"] for r in rows)
            end = max(r["target_date"] for r in rows)
            try:
                obs = _fetch_observed(client, lat, lon, start, end)
            except Exception as exc:
                print(f"  skip cell {lat},{lon}: {type(exc).__name__}")
                continue
            for r in rows:
                hi, lo = obs.get(r["target_date"], (None, None))
                if hi is None:
                    continue
                con.execute(
                    "UPDATE heatwave_forecasts SET observed_tmax_c=?, observed_tmin_c=?, "
                    "observed_status=?, observed_source='era5' WHERE cell_lat=? AND cell_lon=? "
                    "AND issued_date=? AND target_date=?",
                    (hi, lo, _observed_status(r, hi, lo), lat, lon,
                     r["issued_date"], r["target_date"]))
                filled += 1
            con.commit()
    return filled


def score(con) -> List[Dict]:
    rows = con.execute(
        "SELECT lead_days, tmax_c, observed_tmax_c, status, observed_status "
        "FROM heatwave_forecasts WHERE observed_tmax_c IS NOT NULL").fetchall()
    by_lead = defaultdict(list)
    for r in rows:
        by_lead[r["lead_days"]].append(r)
    out = []
    for lead in sorted(by_lead):
        rs = by_lead[lead]
        errs = [r["tmax_c"] - r["observed_tmax_c"] for r in rs if r["tmax_c"] is not None]
        judged = [r for r in rs if r["observed_status"] in ("none",) + HW and r["status"] in ("none",) + HW]
        hits = sum(r["status"] in HW and r["observed_status"] in HW for r in judged)
        misses = sum(r["status"] not in HW and r["observed_status"] in HW for r in judged)
        fa = sum(r["status"] in HW and r["observed_status"] not in HW for r in judged)
        out.append({
            "lead_days": lead, "n": len(rs),
            "tmax_bias_c": round(sum(errs) / len(errs), 2) if errs else None,
            "tmax_mae_c": round(sum(abs(e) for e in errs) / len(errs), 2) if errs else None,
            "hits": hits, "misses": misses, "false_alarms": fa,
            "pod": round(hits / (hits + misses), 2) if hits + misses else None,
            "far": round(fa / (hits + fa), 2) if hits + fa else None,
        })
    return out


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Score logged heatwave forecasts.")
    ap.add_argument("--out", default="forecast_scores.csv")
    ap.add_argument("--no-fetch", action="store_true", help="only score what is already filled")
    args = ap.parse_args(argv)

    con = forecast_log.connect()
    if con is None:
        print("Forecast logging is off (WAVEWARN_FORECAST_LOG=off).")
        return 1
    total = con.execute("SELECT COUNT(*) AS n FROM heatwave_forecasts").fetchone()["n"]
    print(f"{total} forecast rows logged at {forecast_log.describe()}")
    if not args.no_fetch:
        print(f"Filled observations for {fill_observations(con)} rows.")
    table = score(con)
    if not table:
        print("Nothing to score yet: forecasts need to be at least 2 days past their target day.")
        return 0
    print(f"{'lead':>4} {'n':>6} {'bias':>6} {'MAE':>6} {'hits':>5} {'miss':>5} {'FA':>4} {'POD':>5} {'FAR':>5}")
    for t in table:
        print(f"{t['lead_days']:>4} {t['n']:>6} {str(t['tmax_bias_c']):>6} {str(t['tmax_mae_c']):>6} "
              f"{t['hits']:>5} {t['misses']:>5} {t['false_alarms']:>4} {str(t['pod']):>5} {str(t['far']):>5}")
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(table[0].keys()))
        w.writeheader()
        w.writerows(table)
    print(f"Written to {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
