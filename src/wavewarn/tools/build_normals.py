"""
Build the bundled normals file (data/normals_bundle.json.gz) for major Indian
cities, so the backend never has to download them while a user waits.

Run from the backend's src folder (needs internet):

    python -m wavewarn.tools.build_normals
    python -m wavewarn.tools.build_normals --cities my_places.csv   # name,lat,lon

Open-Meteo's free tier allows about 4 new places a minute and about 60 a
day, so the built-in list of ~100 cities takes 2 days. The script is safe to
stop and re-run: every place it has downloaded is kept in the local cache
(~/.wavewarn_cache/normals) and in the bundle, and it stops by itself when
the daily limit is reached. Run it again the next day to continue.

With a paid Open-Meteo key set as OPEN_METEO_API_KEY it finishes in minutes.
Commit the updated data/normals_bundle.json.gz when it is done.
"""

from __future__ import annotations

import argparse
import csv
import sys
from typing import List, Optional, Tuple

from ..heatwave import climatology

# (name, lat, lon): state and UT capitals, the largest cities, and towns that
# regularly top India's heat charts.
CITIES: List[Tuple[str, float, float]] = [
    ("Delhi", 28.61, 77.21), ("Mumbai", 19.08, 72.88), ("Kolkata", 22.57, 88.36),
    ("Chennai", 13.08, 80.27), ("Bengaluru", 12.97, 77.59), ("Hyderabad", 17.39, 78.49),
    ("Ahmedabad", 23.02, 72.57), ("Pune", 18.52, 73.86), ("Surat", 21.17, 72.83),
    ("Jaipur", 26.91, 75.79), ("Lucknow", 26.85, 80.95), ("Kanpur", 26.45, 80.33),
    ("Nagpur", 21.15, 79.09), ("Indore", 22.72, 75.86), ("Bhopal", 23.26, 77.41),
    ("Patna", 25.59, 85.14), ("Vadodara", 22.31, 73.18), ("Ludhiana", 30.90, 75.86),
    ("Agra", 27.18, 78.01), ("Nashik", 20.00, 73.79), ("Varanasi", 25.32, 82.97),
    ("Meerut", 28.98, 77.71), ("Rajkot", 22.30, 70.80), ("Srinagar", 34.08, 74.80),
    ("Aurangabad", 19.88, 75.34), ("Dhanbad", 23.80, 86.43), ("Amritsar", 31.63, 74.87),
    ("Prayagraj", 25.44, 81.85), ("Ranchi", 23.34, 85.31), ("Jabalpur", 23.18, 79.99),
    ("Gwalior", 26.22, 78.18), ("Vijayawada", 16.51, 80.65), ("Jodhpur", 26.24, 73.02),
    ("Madurai", 9.93, 78.12), ("Raipur", 21.25, 81.63), ("Kota", 25.18, 75.83),
    ("Guwahati", 26.14, 91.74), ("Chandigarh", 30.73, 76.78), ("Solapur", 17.66, 75.91),
    ("Bareilly", 28.37, 79.43), ("Moradabad", 28.84, 78.77), ("Mysuru", 12.30, 76.64),
    ("Tiruchirappalli", 10.79, 78.70), ("Bhubaneswar", 20.30, 85.82), ("Salem", 11.66, 78.15),
    ("Thiruvananthapuram", 8.52, 76.94), ("Kochi", 9.93, 76.27), ("Kozhikode", 11.26, 75.78),
    ("Visakhapatnam", 17.69, 83.22), ("Coimbatore", 11.02, 76.96), ("Warangal", 17.97, 79.59),
    ("Guntur", 16.31, 80.44), ("Nellore", 14.44, 79.99), ("Kurnool", 15.83, 78.04),
    ("Tirupati", 13.63, 79.42), ("Anantapur", 14.68, 77.60), ("Ongole", 15.50, 80.05),
    ("Kakinada", 16.99, 82.25), ("Rajahmundry", 17.00, 81.80), ("Ramagundam", 18.76, 79.47),
    ("Adilabad", 19.66, 78.53), ("Hubballi", 15.36, 75.12), ("Belagavi", 15.85, 74.50),
    ("Kalaburagi", 17.33, 76.83), ("Ballari", 15.14, 76.92), ("Mangaluru", 12.91, 74.86),
    ("Panaji", 15.49, 73.83), ("Akola", 20.70, 77.00), ("Amravati", 20.93, 77.75),
    ("Chandrapur", 19.95, 79.30), ("Wardha", 20.75, 78.60), ("Brahmapuri", 20.61, 79.86),
    ("Jalgaon", 21.00, 75.56), ("Bikaner", 28.02, 73.31), ("Churu", 28.30, 74.95),
    ("Phalodi", 27.13, 72.36), ("Barmer", 25.75, 71.39), ("Jaisalmer", 26.92, 70.91),
    ("Sri Ganganagar", 29.90, 73.88), ("Udaipur", 24.59, 73.71), ("Ajmer", 26.45, 74.64),
    ("Banda", 25.48, 80.33), ("Jhansi", 25.45, 78.57), ("Gorakhpur", 26.76, 83.37),
    ("Gaya", 24.80, 85.00), ("Bhagalpur", 25.25, 86.98), ("Daltonganj", 24.04, 84.07),
    ("Jamshedpur", 22.80, 86.20), ("Titlagarh", 20.29, 83.15), ("Jharsuguda", 21.86, 84.01),
    ("Sambalpur", 21.47, 83.97), ("Cuttack", 20.46, 85.88), ("Asansol", 23.68, 86.98),
    ("Bankura", 23.23, 87.07), ("Siliguri", 26.73, 88.40), ("Hisar", 29.15, 75.72),
    ("Rohtak", 28.90, 76.61), ("Bathinda", 30.21, 74.95), ("Dehradun", 30.32, 78.03),
    ("Shimla", 31.10, 77.17), ("Jammu", 32.73, 74.86), ("Khajuraho", 24.85, 79.93),
    ("Damoh", 23.83, 79.44), ("Sagar", 23.84, 78.74), ("Bilaspur", 22.08, 82.15),
    ("Imphal", 24.82, 93.94), ("Agartala", 23.83, 91.29), ("Shillong", 25.58, 91.89),
    ("Aizawl", 23.73, 92.72), ("Kohima", 25.67, 94.11), ("Itanagar", 27.08, 93.61),
    ("Gangtok", 27.33, 88.61), ("Port Blair", 11.62, 92.73), ("Puducherry", 11.94, 79.81),
    ("Leh", 34.15, 77.58),
]


def load_cities(path: str) -> List[Tuple[str, float, float]]:
    with open(path, newline="", encoding="utf-8") as f:
        return [(r["name"], float(r["lat"]), float(r["lon"])) for r in csv.DictReader(f)]


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Build bundled normals for Indian cities.")
    ap.add_argument("--cities", help="CSV with name,lat,lon (default: built-in list)")
    args = ap.parse_args(argv)

    cities = load_cities(args.cities) if args.cities else CITIES
    cells = dict(climatology.load_bundle())
    start = len(cells)
    todo = []
    for name, lat, lon in cities:
        clat, clon = climatology._cell(lat, lon)
        key = f"{clat:.2f}_{clon:.2f}"
        if key not in cells and key not in {k for _, k in todo}:
            todo.append((name, key))

    print(f"{len(cells)} places already bundled, {len(todo)} to go.")
    done = 0
    for name, key in todo:
        clat, clon = (float(x) for x in key.split("_"))
        n = climatology.get_normals(clat, clon, max_wait_s=400)
        # Only keep a real fetch for this cell, never a neighbour's fallback.
        if n is not None and (n.latitude, n.longitude) == (clat, clon):
            cells[key] = n
            done += 1
            print(f"  ok   {name} ({key})", flush=True)
            if done % 5 == 0:
                climatology.write_bundle(cells)
            continue
        if climatology.last_rate_limit_daily:
            print("Open-Meteo daily limit reached. Run again tomorrow to continue.")
            break
        print(f"  skip {name} ({key}): could not download", flush=True)

    if len(cells) > start:
        path = climatology.write_bundle(cells)
        print(f"Saved {len(cells)} places to {path}")
    left = len(todo) - done
    print(f"Added {done} this run, {left} still to go.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
