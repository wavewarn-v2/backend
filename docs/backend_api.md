# WaveWarn backend API

Base URL: your deployment (local: `http://localhost:8000`). Interactive docs: `/docs`. All endpoints are `GET` and return JSON. Errors use FastAPI's `{"detail": ...}` with 400 or 422 for bad input and 502 when a weather provider fails.

Levels: heatwave colours are `green`, `yellow`, `orange`, `red` (and `unknown`). Heat-stress tiers are `safe` (0–19), `caution` (20–39), `moderate` (40–59), `high` (60–79), `extreme` (80–100) and `unknown`.

## API keys and rate limits

Send a key in the `X-API-Key` header (or `?api_key=` for quick tests). Keys are set on the server in `WAVEWARN_API_KEYS`.

- With `API_KEY_REQUIRED=false` (default), requests without a key still work, at the anonymous limit.
- With `API_KEY_REQUIRED=true`, requests without a key get `401`. A wrong key always gets `401`.
- Limits: `RATE_LIMIT_PER_MIN` (default 120) per IP without a key, and `RATE_LIMIT_KEY_PER_MIN` (default 600) per key from one IP.
- Over the limit you get `429 {"detail": ..., "retry_after": <seconds>}` with a `Retry-After` header. Every answer carries `X-RateLimit-Limit` and `X-RateLimit-Remaining`.
- `/`, `/health`, `/ping` and the docs pages are never limited and never need a key.

## Public pages

`GET /privacy` (privacy policy) and `GET /delete-account` (how to delete an account) are plain HTML pages for the Play Store and App Store listings. They never need a key.

## Endpoints used by the app

### `GET /heatwave/analysis/daily`

Heatwave assessment for up to 10 days: per-day IMD-style status and colour, spells, heat stress, region type, normals used and official CAP warnings. The app's main badge comes from `daily[].alert.level`. Each call is also written to the forecast log.

| Name | Required | Default | Notes |
| --- | --- | --- | --- |
| `latitude` | yes |  |  |
| `longitude` | yes |  |  |
| `country_code` | no |  | ISO-2 country code used to discover official WMO/CAP warning sources. |
| `days` | no | `7` |  |
| `region_type` | no |  | IMD region type for India: plains (default, assumed), coastal or hilly. |

Example (shortened):

```json
{
  "location": {
    "latitude": 28.61,
    "longitude": 77.21,
    "country_code": "IN"
  },
  "heatwave_active": true,
  "heatwave_spans": [
    {
      "start_date": "2026-12-04",
      "end_date": "2026-12-13",
      "days": 10,
      "severity": "extreme",
      "category": "severe_heatwave",
      "severe_days": 8,
      "max_departure_c": 12.2
    }
  ],
  "heatwave": {
    "status": "active",
    "classification": "heatwave",
    "severity": "extreme",
    "start_date": "2026-12-04",
    "end_date": "2026-12-13",
    "duration_days": 10,
    "confirmed": true,
    "minimum_consecutive_days": 2,
    "candidate_day_count": 10,
    "category": "severe_heatwave",
    "rule": "imd_style",
    "alert": {
      "level": "red",
      "action": "Take action",
      "reason": "Severe heatwave on 8 days in a row.",
      "date": "2026-12-04"
    },
    "warm_nights": [
      {
        "date": "2026-12-05",
        "type": "warm_night"
      }
    ]
  },
  "heat_stress": {
    "peak_tier": "extreme",
    "peak_date": "2026-12-13",
    "peak_heat_index_c": 74.73
  },
  "data": {
    "weather_provider": "openmeteo",
    "fallback_reason": null,
    "hourly_hours": 240,
    "requested_days": 10,
    "data_status": "forecast"
  },
  "daily": [
    {
      "date": "2026-12-04",
      "max_temperature_c": 43.0,
      "min_temperature_c": 30.0,
      "max_heat_index_c": 52.8,
      "min_night_heat_index_c": 29.17,
      "max_wbgt_proxy_c": 34.77,
      "average_heat_index_c": 35.99,
      "average_wbgt_proxy_c": 26.41,
      "daytime_peak_tier": "extreme",
      "heat_stress_score": 100,
      "nighttime_recovery_score": 83.33,
      "nighttime_recovery_tier": "good",
      "heat_stress_candidate": true,
      "peak_hour": 12,
      "heatwave": {
        "status": "heatwave",
        "basis": "departure",
        "eligible": true,
        "normal_max_c": 38.0,
        "departure_c": 5.0,
        "threshold_c": 40.0,
        "warm_night": null,
        "normal_min_c": 26.0,
        "min_departure_c": 4.0
      },
      "heatwave_candidate": true,
      "alert": {
        "level": "red",
        "action": "Take action",
        "reason": "Severe heatwave on 8 days in a row."
      }
    }
  ],
  "model": {
    "name": "WaveWarn heatwave model",
    "version": "heatwave-v2",
    "rule": "imd_style",
    "minimum_consecutive_days": 2,
    "region_type": "plains",
    "region_type_assumed": false,
    "region": {
      "region_type": "plains",
      "source": "coast_dist
```

#### Cold waves

The same response has a `coldwave` block, and each day in `daily` has `coldwave` and `cold_alert` (same shape as `alert`).

- India (IMD-style, WaveWarn estimate): a day counts once Tmin falls to 10 °C on the plains, 15 °C on the coast or 0 °C in the hills. Then 4.5–6.4 °C below the normal minimum is a cold wave and more than 6.4 °C below is a severe cold wave. On the plains, Tmin ≤ 4 °C is a cold wave and ≤ 2 °C a severe one whatever the normal. `cold_day` flags days whose maximum is 4.5 °C or more below normal. Spells need 2 days in a row.
- Elsewhere: Tmin at least 5 °C below the local normal, 3 days in a row (`rule: departure_5c`).
- Colours follow the heatwave ones (yellow, orange, red).

```json
"coldwave": {
  "rule": "imd_style_cold",
  "region_type": "plains",
  "alert": {"level": "orange", "action": "Be prepared", "reason": "Severe cold wave on 2 days in a row.", "date": "2027-01-02"},
  "spells": [{"start_date": "2027-01-02", "end_date": "2027-01-04", "days": 3, "category": "severe_cold_wave", "severe_days": 2, "coldest_date": "2027-01-04", "coldest_min_temperature_c": 1.0}],
  "cold_days": [],
  "advice": "Cold wave. Stay indoors in the early morning, ...",
  "note": "WaveWarn estimate from the forecast, not an official IMD warning."
}
```

### `GET /risk/model/forecast`

Ten-day hourly heat-stress forecast (score 0–100, tier, drivers) with a daily summary and air quality. Use `aqi_standard=naqi` for India.

Each hour also has the weather type (`condition`: clear, mostly_clear, partly_cloudy, cloudy, fog, drizzle, rain, showers, thunderstorm, snow; from the WMO weather code, or guessed from cloud cover when `condition_source` is `cloud_cover`), UV index, chance of rain, an indicative hourly AQI (first 5 days only; official AQI uses 24 h / 8 h averages) and `risk.insight`, a one-line tip built from that hour's numbers. When the OpenWeather fallback is used there is no sun or WBGT data and the forecast covers about 48 hours.

| Name | Required | Default | Notes |
| --- | --- | --- | --- |
| `lat` | yes |  | Latitude |
| `lon` | yes |  | Longitude |
| `days` | no | `10` | Forecast days |
| `aqi_standard` | no | `us_epa` | AQI scale: us_epa (default) or naqi (India CPCB). |
| `persona` | no |  | Persona id (see /alerts/personas) to tailor each hour's tip. |

Example (shortened):

```json
{
  "ok": true,
  "location": {
    "lat": 28.61,
    "lon": 77.21
  },
  "provider": "openmeteo",
  "fallback_reason": null,
  "days_requested": 10,
  "days_returned": 10,
  "days": [
    {
      "date": "2026-12-04",
      "hourly": [
        {
          "hour": 12,
          "weather": {
            "temperature_c": 43.0,
            "humidity_percent": 35,
            "wind_speed_kmh": 6.0,
            "solar_radiation": 800.0,
            "cloud_cover_percent": 10,
            "uv_index": 10.0,
            "precipitation_probability_percent": 5,
            "weather_code": 0,
            "condition": "clear",
            "condition_label": "Clear",
            "condition_source": "weather_code",
            "is_day": true
          },
          "air_quality": {
            "aqi": 96,
            "category": "satisfactory",
            "standard": "naqi"
          },
          "risk": {
            "score": 93,
            "tier": "extreme",
            "drivers": {
              "heat_index_c": 52.8,
              "wbgt_proxy_c": 34.8,
              "apparent_temperature_c": 47.8
            },
            "insight": "Dangerous heat, feels like 53°. Stay indoors or in cool shade; UV 10 is very high, cover up."
          }
        }
      ],
      "daily": {
        "max_score": 93,
        "min_score": 28,
        "avg_score": 48.12,
        "tier": "extreme",
        "peak_hour": 12,
        "safest_hour": 0,
        "max_temperature_c": 43.0,
        "min_temperature_c": 30.0,
        "avg_humidity_percent": 35.0,
        "air_quality": {
          "aqi": 86,
          "tier": "unhealthy_for_sensitive",
          "category": "satisfactory",
          "standard": "naqi",
          "standard_name": "India CPCB National Air Quality Index (approximate)",
          "pm25_ugm3": 51.5,
          "pm10_ugm3": 92.0,
          "no2_ugm3": 24.0,
          "dominant": "pm25",
          "o3_ppb": 30.0,
          "o3_ugm3": 60.0,
          "source": "Open-Meteo AQ",
          "confidence": "high",
          "data_status": "forecast",
          "components": {
            "pm25": 86,
            "pm10": 92,
            "o3": 60,
            "no2": 30
          }
        },
        "insight": "Extreme heat, satisfactory AQI • Peak around 12:00",
        "data_status": "forecast"
      }
    }
  ]
}
```

Air quality uses four pollutants: PM2.5, PM10, ozone and NO2. The AQI is the highest of their sub-indices, and `dominant` names the pollutant that set it (`pm25`, `pm10`, `o3` or `no2`). Values come from daily means of the hourly forecast, so they approximate the official 24-hour (PM, NO2) and 8-hour (ozone) indices. Each hour's `air_quality` also carries `dominant`.

### `GET /risk/model/live`

Current conditions and heat stress for the present hour.

| Name | Required | Default | Notes |
| --- | --- | --- | --- |
| `lat` | yes |  | Latitude |
| `lon` | yes |  | Longitude |

Example (shortened):

```json
{
  "ok": true,
  "when": "2026-12-04T15:11:43.607863+00:00",
  "weather_time_local": "2026-12-04T20:00",
  "data_status": "forecast",
  "provider": "openmeteo",
  "fallback_reason": null,
  "location": {
    "lat": 28.61,
    "lon": 77.21
  },
  "score": 28,
  "tier": "caution",
  "weather": {
    "temperature_c": 30.0,
    "humidity_percent": 35,
    "wind_speed_kmh": 6.0,
    "solar_radiation": 0.0,
    "cloud_cover_percent": 10
  },
  "drivers": {
    "heat_index_c": 29.2,
    "wbgt_proxy_c": 22.5,
    "apparent_temperature_c": 29.7
  }
}
```

### `GET /alerts/check`

Alerts and today's advice for one place and persona. `outlook` gives the heatwave colour for the next 5 days and whether it reaches this persona's alert colour (`for_you`). `exposure` gives today's heat-stress score for each hour of the persona's exposure window; `above_limit` marks hours at or above the persona's alert score. Alert ids are stable, so the app notifies only about ids it has not shown before. An escalation (orange to red) gets a new id.

| Name | Required | Default | Notes |
| --- | --- | --- | --- |
| `latitude` | yes |  |  |
| `longitude` | yes |  |  |
| `persona` | no | `general` | One of: general, outdoor_worker, older_adult, student, commuter, indoor |
| `country_code` | no |  | ISO-2 country code |
| `days` | no | `3` | How many days ahead to alert on |

Example (shortened):

```json
{
  "persona": "outdoor_worker",
  "today": {
    "date": "2026-12-04",
    "level": "red",
    "text": "Avoid hard work outside from 11 AM to 4 PM. Work in pairs, rest often in shade and drink ORS. Dizziness, confusion or no sweating is an emergency: call 108 or 112.",
    "coolest_daytime_hours": [
      6,
      18,
      19
    ]
  },
  "alerts": [
    {
      "id": "28.61,77.21|heatwave|2026-12-04|red",
      "kind": "heatwave",
      "level": "red",
      "date": "2026-12-04",
      "title": "Red heatwave alert today",
      "body": "Severe heatwave on 8 days in a row. Highs up to 43°C. Avoid hard work outside from 11 AM to 4 PM. Work in pairs, rest often in shade and drink ORS. Dizziness, confusion or no sweating is an emergency: call 108 or 112.",
      "priority": "high"
    }
  ],
  "outlook": [
    {"date": "2026-12-04", "level": "red", "for_you": true, "max_temperature_c": 43.0},
    {"date": "2026-12-05", "level": "orange", "for_you": true, "max_temperature_c": 42.1}
  ],
  "exposure": {
    "label": "work hours",
    "windows": [[8, 18]],
    "limit_score": 60,
    "hours": [{"hour": 8, "score": 41, "tier": "moderate", "above_limit": false}]
  },
  "location": {
    "latitude": 28.61,
    "longitude": 77.21,
    "country_code": "IN"
  },
  "official_status": "OFFICIAL SOURCE UNAVAILABLE",
  "disclaimer": "WaveWarn estimate in IMD style, not an official IMD warning. General guidance, not medical advice."
}
```

Alert `kind` is one of `official`, `heatwave`, `cold_wave`, `heat_stress`, `warm_night`, `air_quality` (that is also their order).

### `GET /alerts/personas`

The persona presets for the app's picker: thresholds, exposure hours and advice per colour.

No parameters.

Example (shortened):

```json
{
  "personas": [
    {
      "id": "general",
      "label": "General",
      "description": "Healthy adult with a mix of indoor and outdoor time.",
      "heatwave_min_level": "orange",
      "heat_stress_min_score": 80,
      "exposure_hours": [
        [
          10,
          18
        ]
      ],
      "exposure_label": "daytime",
      "aq_min_tier": "unhealthy",
      "warm_nights": false,
      "advice": {
        "green": "No heatwave. Drink water through the day.",
        "yellow": "Hot spell. Carry water, wear light loose clothes and take breaks in shade.",
        "orange": "Heatwave. Avoid the sun from noon to 4 PM, drink plenty of water and keep rooms cool.",
        "red": "Severe heatwave. Stay out of the sun from 11 AM to 4 PM. Drink water every 20-30 minutes even if not thirsty. Check on people living alone."
      }
    }
  ]
}
```

### `GET /me/safe-hours`

Which hours are safe for this person to work, travel, exercise or be out, today and the next days (the app's Safe hours screen). Every waking hour (5 AM to 10 PM) is judged against the person's own heat limit, plus work-rest steps for outdoor work (WBGT estimate), polluted air, strong sun and storms, and grouped into plain windows (`ok`, `care`, `avoid`).

| Name | Required | Default | Notes |
| --- | --- | --- | --- |
| `latitude`, `longitude` | yes |  |  |
| `activity` | no | `general` | `general`, `travel`, `work`, `exercise` or `errands` |
| `travel_mode` | no | `two_wheeler` | For travel: `walk`, `two_wheeler`, `bus`, `car_ac` (AC car is one level softer) |
| `duration_h` | no | `1` | 0.5 to 12. The best start time is found for a task this long |
| `days` | no | `3` | 1 to 7 |
| heat profile | no |  | Same as `/me/briefing`: `age`, `health`, `routine`, `cooling`, `tolerance`, `used_to`, `recent`, `home_summer_high_c`, `home_month_high_c`, `days_here` |

Each day has `summary` ("Safe until 10 AM · Avoid 12 PM–5 PM · Safe again after 6 PM"), `windows[]` (kind, span, feels range, reasons), `slots.best` / `slots.next` / `slots.worst` for the task, `work_plan[]` for outdoor work (work normally, 45/15, 30/30, 15/45 minutes work/rest, stop), `tips[]` and `hours[]`.

The push loop also sends one "Today's safe hours" message per phone between 6 and 10 AM local time on days with hours to avoid, for the home, current or work place, using the heat limit sent at registration.

### Push: `POST /push/register`, `POST /push/unregister`

Server-sent heat alerts by Firebase Cloud Messaging. Only works when the server has `FIREBASE_SERVICE_ACCOUNT_JSON`; otherwise `/push/register` answers 503 and the app keeps its own background check.

The app registers its FCM token with its persona, UTC offset (for quiet hours) and up to 10 places. Every `PUSH_CHECK_MINUTES` (default 60) the server runs the `/alerts/check` logic for each place and pushes alert ids that phone has not been sent. From 10 PM to 6 AM in the phone's time only high-priority alerts are pushed. Tokens that FCM reports as gone are removed; phones that have not re-registered for 60 days are forgotten.

```json
POST /push/register
{
  "token": "<FCM token>",
  "platform": "android",
  "persona": "outdoor_worker",
  "utc_offset_min": 330,
  "places": [{"name": "Delhi", "lat": 28.61, "lon": 77.21, "country_code": "IN"}]
}
-> {"ok": true, "places": 1, "check_every_minutes": 60}

POST /push/unregister
{"token": "<FCM token>"}
```

Admin (header `X-Admin-Token`): `GET /push/status` (FCM set up, storage, device count, last run) and `POST /push/run` (run the check now).

Registrations are kept in Postgres when `WAVEWARN_DB_URL` or `WAVEWARN_FORECAST_DB_URL` is set (needed on Render's free plan), otherwise in a SQLite file.

## Other endpoints

| Endpoint | Parameters | Purpose |
| --- | --- | --- |
| `GET /` | – | Service banner |
| `GET/POST /admin/config` | – | Read or change runtime settings (needs `X-Admin-Token`) |
| `GET /admin/status` | – | Provider and cache status (needs `X-Admin-Token`) |
| `GET /forecast/air/hourly` | `lat`, `lon`, `days` | Hourly air-quality forecast |
| `GET /forecast/air/summary` | `lat`, `lon`, `aq_days`, `extend_days` | Daily air-quality summary |
| `GET /health` | – | Health check for load balancers |
| `GET /ping` | – | Quick check |
| `GET /risk/heat/daily` | `lat`, `lon`, `provider`, `days` | Daily heat-stress summary from a chosen provider |
| `GET /risk/heat/hourly` | `lat`, `lon`, `provider`, `days` | Heat stress per hour from a chosen provider |
| `GET /risk/model/timeline` | `lat`, `lon`, `hours` | Hourly heat stress for the next N hours |
| `GET /risk/unified/daily` | `lat`, `lon`, `days_hourly`, `extend_days`, `w_heat`, `w_aqi`, `use_waqi_day1` | Heat and air quality combined per day |
| `GET /risk/unified/hourly` | `lat`, `lon`, `days`, `w_heat`, `w_aqi` | Heat and air quality combined per hour (weighted) |
| `GET /sources/air/openmeteo` | `lat`, `lon`, `days` | Raw Open-Meteo air quality |
| `GET /sources/aq/waqi` | `lat`, `lon` | Nearest WAQI station |
| `GET /sources/openaq/nearby` | `lat`, `lon`, `radius_m`, `expand_search`, `hours`, `max_locations` | Nearby OpenAQ stations |
| `GET /sources/openweather/hourly/normalized` | `lat`, `lon`, `days`, `hours` | OpenWeather hourly in WaveWarn's shape |
| `GET /sources/openweather/onecall/raw` | `lat`, `lon`, `exclude`, `units` | Raw OpenWeather One Call |
| `GET /sources/power` | `url` | NASA POWER passthrough |
| `GET /sources/wx/openmeteo` | `lat`, `lon`, `days`, `include_uv`, `include_apparent` | Raw Open-Meteo weather |
| `GET /sources/wx/provider` | `lat`, `lon`, `days`, `prefer` | Weather through the provider fallback layer |

Retired on purpose (they invented scores or used a second heat formula): `/live-risk`, `/risk/timeline`, `/sources/openmeteo-hourly`, `/forecast/daily`.
