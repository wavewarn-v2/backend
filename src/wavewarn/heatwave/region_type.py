"""
Work out IMD's region type (plains, coastal, hilly) for a place in India.

IMD uses a lower heatwave threshold for coastal stations (37 C) and hilly
regions (30 C) than for the plains (40 C). IMD does not publish a distance
or height cut-off for these, so this module uses simple, documented rules:

* hilly   - ground elevation of HILLY_MIN_ELEVATION_M or more. The elevation
            comes from the weather provider (Open-Meteo returns the grid
            elevation with every forecast).
* coastal - within COASTAL_MAX_DISTANCE_KM of a coarse outline of India's
            mainland coast, or on the Andaman & Nicobar or Lakshadweep
            islands.
* plains  - everything else.

The coastline is a hand-made outline of about 80 points, accurate to roughly
10-15 km. That is fine for choosing a threshold, but places right on the
cut-off can land on either side, so the result always says how it was found
and the caller can override it with an explicit region_type.
"""

from __future__ import annotations

import math
from dataclasses import asdict, dataclass
from typing import Any, Dict, List, Optional, Tuple

HILLY_MIN_ELEVATION_M = 1000.0
COASTAL_MAX_DISTANCE_KM = 40.0

# Mainland coast, from the Pakistan border (Kutch) round to the Bangladesh
# border (Sundarbans). (lat, lon)
INDIA_COAST: List[Tuple[float, float]] = [
    (23.60, 68.40), (23.22, 68.72), (22.83, 69.35), (22.75, 69.70),
    (23.00, 70.22), (22.95, 70.45), (22.68, 70.30), (22.50, 70.00),
    (22.43, 69.83), (22.47, 69.07), (22.24, 68.97), (21.64, 69.60),
    (21.12, 70.12), (20.90, 70.37), (20.71, 70.98), (20.87, 71.37),
    (20.97, 71.55), (21.77, 72.15), (22.30, 72.62), (21.70, 72.53),
    (21.10, 72.65), (20.60, 72.90), (20.41, 72.83), (19.97, 72.71),
    (19.40, 72.78), (18.93, 72.82), (18.64, 72.87), (18.33, 72.96),
    (17.70, 73.15), (16.99, 73.28), (16.06, 73.46), (15.86, 73.63),
    (15.49, 73.82), (14.80, 74.12), (13.98, 74.55), (13.35, 74.70),
    (12.87, 74.83), (12.50, 74.98), (11.87, 75.35), (11.25, 75.77),
    (10.77, 75.92), (9.96, 76.24), (9.49, 76.32), (8.88, 76.58),
    (8.48, 76.92), (8.08, 77.55), (8.80, 78.15), (9.28, 79.30),
    (9.74, 79.02), (10.30, 79.85), (10.77, 79.85), (10.92, 79.85),
    (11.75, 79.77), (11.93, 79.83), (12.62, 80.20), (13.08, 80.29),
    (13.42, 80.32), (14.25, 80.12), (15.00, 80.05), (15.50, 80.20),
    (15.85, 80.75), (16.17, 81.20), (16.30, 81.70), (16.95, 82.25),
    (17.69, 83.30), (18.33, 84.12), (19.26, 84.90), (19.70, 85.45),
    (19.80, 85.82), (20.26, 86.67), (20.80, 86.95), (21.45, 87.05),
    (21.62, 87.52), (22.03, 88.08), (21.65, 88.05), (21.60, 88.60),
    (21.65, 89.10),
]


@dataclass
class RegionResult:
    region_type: str
    source: str  # "user", "elevation", "coast_distance", "island", "default"
    elevation_m: Optional[float]
    coast_distance_km: Optional[float]

    def to_dict(self) -> Dict[str, Any]:
        d = asdict(self)
        for k in ("elevation_m", "coast_distance_km"):
            if d[k] is not None:
                d[k] = round(d[k], 1)
        return d


def _to_xy(lat: float, lon: float, lat0: float) -> Tuple[float, float]:
    """Local flat projection in km around latitude lat0."""
    kx = 111.32 * math.cos(math.radians(lat0))
    return lon * kx, lat * 110.57


def _point_segment_km(
    p: Tuple[float, float],
    a: Tuple[float, float],
    b: Tuple[float, float],
) -> float:
    lat0 = p[0]
    px, py = _to_xy(p[0], p[1], lat0)
    ax, ay = _to_xy(a[0], a[1], lat0)
    bx, by = _to_xy(b[0], b[1], lat0)
    dx, dy = bx - ax, by - ay
    seg2 = dx * dx + dy * dy
    t = 0.0 if seg2 == 0 else max(
        0.0, min(1.0, ((px - ax) * dx + (py - ay) * dy) / seg2)
    )
    cx, cy = ax + t * dx, ay + t * dy
    return math.hypot(px - cx, py - cy)


def coast_distance_km(lat: float, lon: float) -> float:
    """Distance in km to the outline of India's mainland coast."""
    return min(
        _point_segment_km((lat, lon), INDIA_COAST[i], INDIA_COAST[i + 1])
        for i in range(len(INDIA_COAST) - 1)
    )


def _on_islands(lat: float, lon: float) -> bool:
    andaman_nicobar = 6.0 <= lat <= 14.5 and 92.0 <= lon <= 94.5
    lakshadweep = 8.0 <= lat <= 12.5 and 71.5 <= lon <= 74.0
    return andaman_nicobar or lakshadweep


def detect_region_type(
    lat: float,
    lon: float,
    elevation_m: Optional[float] = None,
) -> RegionResult:
    """Best guess of IMD region type for a point in India."""
    elev = None
    try:
        if elevation_m is not None and math.isfinite(float(elevation_m)):
            elev = float(elevation_m)
    except (TypeError, ValueError):
        elev = None

    if elev is not None and elev >= HILLY_MIN_ELEVATION_M:
        return RegionResult("hilly", "elevation", elev, None)

    if _on_islands(lat, lon):
        return RegionResult("coastal", "island", elev, 0.0)

    dist = coast_distance_km(lat, lon)
    if dist <= COASTAL_MAX_DISTANCE_KM:
        return RegionResult("coastal", "coast_distance", elev, dist)

    # Without an elevation we cannot rule out hills, so say it was a default.
    return RegionResult(
        "plains",
        "coast_distance" if elev is not None else "default",
        elev,
        dist,
    )
