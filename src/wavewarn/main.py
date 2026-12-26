# src/wavewarn/main.py
from contextlib import asynccontextmanager
from pathlib import Path
import os

# ---- Load environment variables from <repo>/.env BEFORE importing routes ----
try:
    from dotenv import load_dotenv
    # parents[2] = repository root (…/src/wavewarn/main.py -> …/)
    load_dotenv(dotenv_path=Path(__file__).resolve().parents[2] / ".env")
except Exception as e:
    # Don't crash if dotenv isn't installed; you can still export vars in shell
    print("[ENV] dotenv load skipped/failed:", e)

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

# ---- Import routers AFTER env is loaded ----
from .routes import power
from .routes import risk
from .routes import air_quality_openmeteo
from .routes import forecast_air_summary
from .routes import forecast_air_hourly
from .routes import risk_heat
from .routes import weather_openmeteo
from .routes import risk_unified
from .routes import risk_unified_daily
from .routes import waqi
from .routes import weather_provider
from .routes import weather_openweather
from .routes import openaq
from .routes import admin_status
from .routes import admin_config
from .routes import heatwave_analysis
from .routes import alerts
from .routes import push
from .routes import legal
from .routes import me
from .routes import watch
from .routes import places
from .middleware.logging import RequestLogMiddleware
from .middleware.access import AccessMiddleware, AccessSettings, describe as describe_access

# REMOVED (step 1): routes/live_risk.py and routes/timeline.py were stubs that
# returned fake scores derived from the latitude/longitude digits. A safety app
# must never show invented risk values. Use /risk/model/live and
# /risk/model/timeline (real weather data) instead.


# RETIRED (step 3b): routes/openmeteo_hourly.py (/sources/openmeteo-hourly) and
# routes/forecast_unified.py (/forecast/daily). They used a second heat formula and a
# fixed 40 C heatwave rule. Use /risk/model/*, /risk/heat/* and /heatwave/analysis/daily.

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Report only whether secrets are present - never print any part of them.
    for name in ("OPENAQ_API_KEY", "WAQI_TOKEN", "OWM_API_KEY"):
        print(f"[ENV] {name}: {'set' if os.getenv(name) else 'MISSING'}")
    if not os.getenv("ADMIN_TOKEN"):
        print("[ENV] ADMIN_TOKEN not set -> /admin/* routes are disabled")
    print(describe_access(AccessSettings.from_env()))

    # Server-side heat alerts by Firebase push, only when FCM is set up.
    push_task = None
    from .utils import fcm as _fcm
    if _fcm.configured():
        import asyncio
        from .heatwave import push_runner
        push_task = asyncio.create_task(push_runner.loop())
        print(f"[ENV] Firebase push: on, checks every {push_runner.interval_minutes()} min")
    else:
        print("[ENV] Firebase push: off (FIREBASE_SERVICE_ACCOUNT_JSON not set)")

    if os.getenv("DEBUG_ROUTES") == "1":
        print("=== Registered routes ===")
        for r in app.routes:
            methods = ",".join(sorted(getattr(r, "methods", None) or [])) or "-"
            print(f"{methods:15} {getattr(r, 'path', '-')}")
        print("=========================")
    yield
    if push_task is not None:
        push_task.cancel()


app = FastAPI(title="Wave Warn V2 API", lifespan=lifespan)


# ---- Errors as JSON, inside CORS ----
# An unhandled error normally becomes a bare 500 from the outermost layer,
# without CORS headers, so browsers report it as a network failure
# ("XMLHttpRequest onError"). Catching it here, as the innermost layer, lets
# CORS add its headers and the app see a real 500 with a reason.
@app.middleware("http")
async def _errors_as_json(request, call_next):
    try:
        return await call_next(request)
    except Exception as e:  # noqa: BLE001
        import logging
        from fastapi.responses import JSONResponse
        logging.getLogger("wavewarn").exception("Unhandled error on %s", request.url.path)
        return JSONResponse(status_code=500, content={
            "detail": "Server error",
            "error": type(e).__name__,
            "path": request.url.path,
        })


# ---- API keys and rate limits (middleware/access.py) ----
# Added before CORS so that 401/429 answers still carry CORS headers.
app.add_middleware(AccessMiddleware)

# ---- CORS ----
# The API uses no cookies, so credentials are never needed. Set CORS_ORIGINS to
# a comma-separated list of your web front-end origins in production.
_origins = [o.strip() for o in os.getenv("CORS_ORIGINS", "").split(",") if o.strip()]
app.add_middleware(
    CORSMiddleware,
    allow_origins=_origins or ["*"],
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(RequestLogMiddleware)


# ---- Core health & utility routes ----
@app.get("/")
def root():
    return {"msg": "Wave Warn V2 backend is running", "docs": "/docs"}


@app.get("/health")
def health_check():
    from .utils import openmeteo_gate
    return {"status": "ok", "service": "wavewarn-backend", "open_meteo": openmeteo_gate.status()}


@app.get("/ping")
def ping():
    return {"status": "ok"}


# ---- Register feature routers ----
app.include_router(power.router)
app.include_router(risk.router, tags=["risk"])
app.include_router(openaq.router, tags=["sources-openaq"])
app.include_router(air_quality_openmeteo.router, tags=["sources-air"])
app.include_router(forecast_air_summary.router, tags=["forecast"])
app.include_router(forecast_air_hourly.router, tags=["forecast"])
app.include_router(weather_openmeteo.router, tags=["sources-weather"])
app.include_router(risk_heat.router, tags=["risk"])
app.include_router(risk_unified.router, tags=["risk"])
app.include_router(risk_unified_daily.router, tags=["risk"])
app.include_router(waqi.router, tags=["sources-air"])
app.include_router(weather_provider.router, tags=["sources-weather"])
app.include_router(weather_openweather.router, tags=["sources-weather"])
app.include_router(admin_status.router)
app.include_router(admin_config.router)
app.include_router(heatwave_analysis.router, tags=["risk"])
app.include_router(alerts.router)
app.include_router(push.router)
app.include_router(legal.router)
app.include_router(me.router)
app.include_router(watch.router)
app.include_router(places.router)
