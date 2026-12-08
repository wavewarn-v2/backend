# WaveWarn backend

FastAPI service behind the WaveWarn heat-safety app. For any place it gives:

- **Heatwave alerts in IMD style.** Each day is compared with the place's own 1981–2010 normal. India uses IMD rules: 40 °C on the plains, 37 °C on the coast and 30 °C in the hills, combined with how far the day is above normal. Elsewhere the rule is the 90th percentile over 3 days. Each day gets a green, yellow, orange or red colour.
- **Heat stress (0–100).** This measures how hard heat and humidity are on the body, hour by hour, using heat index and WBGT.
- **Air quality.** India uses the CPCB NAQI scale and other countries use US EPA.
- **Official warnings.** It reads the CAP feeds of the national weather service, discovered from the WMO register.
- **Personalised alerts.** There are six personas (general, outdoor worker, older adult, student, commuter, indoors). Each one changes when to warn and what to advise.

WaveWarn's own alerts are estimates, not official IMD warnings, and the advice is general guidance, not medical advice.

## Run locally

```
python -m venv .venv
.venv\Scripts\activate            # Windows (macOS/Linux: source .venv/bin/activate)
pip install -r requirements-dev.txt
copy env.example .env             # then fill in the keys
cd src
uvicorn wavewarn.main:app --reload --port 8000
```

Interactive docs are at http://localhost:8000/docs. The app reads the backend address from `API_BASE_URL` in its `env.json`.

## Tests

```
pytest -q                 # offline tests (run from the repo root)
pytest -m integration     # live calls to the weather and CAP services
```

GitHub Actions runs the offline tests and a Docker build on every push (`.github/workflows/tests.yml`).

## Deploy

- **Docker:** `docker build -t wavewarn-backend .`, then `docker run -p 8000:8000 --env-file .env -v wavewarn-data:/data wavewarn-backend`.
- **Render:** go to New > Blueprint and pick this repo. `render.yaml` sets up a Docker web service on the free plan. Free instances sleep when idle and lose `/data` (forecast log, fetched normals) on every restart; the bundled normals still work. For production, set `plan: starter` and uncomment the 1 GB disk on `/data` in `render.yaml`.

## Configuration (`.env`)

| Variable | What it does |
| --- | --- |
| `OPENAQ_API_KEY`, `WAQI_TOKEN`, `OWM_API_KEY` | Air-quality and fallback weather providers |
| `OPEN_METEO_API_KEY` | Optional paid Open-Meteo plan (removes the free-tier limit) |
| `WEATHER_PROVIDER_PREFER` | `auto` (Open-Meteo, then OpenWeather), `openmeteo` or `openweather` |
| `CORS_ORIGINS` | Comma-separated web origins allowed to call the API. Empty means any. |
| `ADMIN_TOKEN` | Turns on `/admin/*`. Off when unset. |
| `WAVEWARN_API_KEYS` | API keys as `name:key` pairs, comma-separated. Make one with `python -m wavewarn.tools.make_api_key <name>` |
| `API_KEY_REQUIRED` | `true` refuses requests without a valid key (401). Default `false` |
| `RATE_LIMIT_PER_MIN` | Requests per minute per IP without a key (default 120, `0` = off). Over the limit: 429 with `Retry-After` |
| `WAVEWARN_CONTACT_EMAIL` | Contact address shown on the public `/privacy` and `/delete-account` pages (the store links) |
| `RATE_LIMIT_KEY_PER_MIN` | Requests per minute per key from one IP (default 600, `0` = off) |
| `WAVEWARN_CACHE_DIR` | Where normals and the forecast log are kept (default `~/.wavewarn_cache`) |
| `WAVEWARN_FORECAST_LOG` | Path of the forecast log, or `off` |
| `FIREBASE_SERVICE_ACCOUNT_JSON` | Firebase service-account key (raw JSON or base64). Turns on server-sent push alerts (`/push/*`) |
| `PUSH_CHECK_MINUTES` | How often the server checks registered phones (default 60, minimum 15) |
| `WAVEWARN_DB_URL` | Postgres for push registrations (defaults to `WAVEWARN_FORECAST_DB_URL`) |
| `WAVEWARN_FORECAST_DB_URL` | Postgres connection string (e.g. Supabase "Session pooler" URI) to keep the forecast log in a database instead of a file. Use it on Render's free plan, where files are wiped on restart |

Never commit `.env`.

## Tools (run from `src`)

| Command | Use |
| --- | --- |
| `python -m wavewarn.tools.build_normals` | Refresh the bundled normals (`src/wavewarn/data/normals_bundle.json.gz`, 115 Indian cities) |
| `python -m wavewarn.tools.backtest_heatwave` | Replay past heatwaves and calm periods. Last run: 8/11 caught, 0/6 false alarms. |
| `python -m wavewarn.tools.make_api_key <name>` | Print a new `name:key` API key pair |
| `python -m wavewarn.tools.verify_forecasts` | Score logged forecasts against what happened (bias, error, hits, misses, false alarms) |

## Layout

```
src/wavewarn/
  main.py                 app, CORS, router list
  routes/                 HTTP endpoints (see docs/backend_api.md)
  heatwave/
    heatwave_math.py      the one heat-stress model (heat index, WBGT, tiers)
    imd_heatwave.py       IMD-style day status, spells and colours
    climatology.py        1981-2010 normals (bundle, disk cache, Open-Meteo archive)
    region_type.py        plains / coastal / hilly for India
    personas.py           persona presets and advice
    alert_engine.py       which alerts a person should get
    cap_*.py              official CAP warnings (WMO register, feeds, parsing, cache)
  utils/                  providers, AQI scales, forecast log, settings
  tools/                  build_normals, backtest_heatwave, verify_forecasts
  data/                   bundled normals
  tests/
```
