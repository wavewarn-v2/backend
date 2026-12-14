import httpx

class PowerError(Exception):
    pass

def fetch_power_json(url: str):
    """Fetch daily NASA POWER JSON data."""
    if not url.startswith("https://power.larc.nasa.gov/"):
        raise PowerError("Invalid NASA POWER URL.")
    with httpx.Client(timeout=30.0) as c:
        r = c.get(url, headers={"Accept": "application/json"})
    r.raise_for_status()
    return r.json()

def normalize_power(js):
    """
    Convert NASA POWER JSON into clean daily rows.

    NOTE: this used to attach a made-up risk_score/tier (temperature*2 + RH*0.3).
    That second heat formula has been removed: POWER is a DATA source (used for
    climatology), not a risk engine. Heat risk comes from heatwave_math only.
    """
    params = js["properties"]["parameter"]
    dates = sorted(next(iter(params.values())).keys())
    rows = []
    for d in dates:
        rows.append({
            "date": f"{d[:4]}-{d[4:6]}-{d[6:8]}",
            "TMAX": params.get("T2M_MAX", {}).get(d),
            "TMIN": params.get("T2M_MIN", {}).get(d),
            "RH":   params.get("RH2M", {}).get(d),
            "WS":   params.get("WS2M", {}).get(d),
            "SW":   params.get("ALLSKY_SFC_SW_DWN", {}).get(d),
            "SRC":  "POWER",
        })
    return rows
