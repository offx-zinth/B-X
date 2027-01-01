from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from .routers import auth, ingest, graph, formulas, simulations, ai, dashboard, reports, system, operations, integrations, analytics, billing
from .core.observability import ObservabilityMiddleware
from .core.ratelimit import RateLimitMiddleware
from .core.store import backend, store_error
from .core.config import settings
from .services import scheduler as _scheduler

# Sentry: release-tagged error monitoring when SENTRY_DSN is set (both API
# and worker processes share this entrypoint).
try:
    import os as _os
    import sentry_sdk as _sentry
    _dsn = _os.environ.get("SENTRY_DSN", "")
    if _dsn:
        _sentry.init(dsn=_dsn, traces_sample_rate=float(_os.environ.get("SENTRY_TRACES", "0.1")),
                     environment=_os.environ.get("ENV", "production"), release="xray-api@1.0.0")
except Exception:
    pass

@asynccontextmanager
async def lifespan(_: FastAPI):
    settings.validate_runtime()
    _scheduler.start(interval_seconds=60)
    try:
        yield
    finally:
        await _scheduler.stop()


app = FastAPI(title="Business X-Ray API", version="1.0.0",
              description="Executable operational graph: graph is source of truth, AI orchestrates deterministic engines.",
              docs_url="/docs", openapi_url="/openapi.json", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[o.strip() for o in settings.ALLOWED_ORIGINS.split(",") if o.strip()],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "X-API-Key", "X-Requested-With"],
)
app.add_middleware(RateLimitMiddleware)
app.add_middleware(ObservabilityMiddleware)


@app.get("/health")
def health():
    be = backend()
    return {"ok": True, "graph": "source-of-truth", "ai": "orchestrator",
            "store": be, "degraded": be != "postgres",
            "store_error": store_error() or None, "scheduler": _scheduler.status(), "version": "1.0.0"}

@app.get("/ready")
def ready():
    be = backend()
    production = settings.ENV.strip().lower() in {"production", "prod"}
    is_ready = not production or be == "postgres"
    return JSONResponse(
        {"ready": is_ready, "store": be, "degraded": be != "postgres"},
        status_code=200 if is_ready else 503,
    )


_ROUTERS = [auth.router, ingest.router, graph.router, formulas.router,
            simulations.router, ai.router, dashboard.router, reports.router,
            system.router, operations.router, integrations.router,
            analytics.router, billing.router]

for _r in _ROUTERS:
    app.include_router(_r)
    # Versioned API (spec section 32): /api/v1/* mirrors unprefixed routes.
    app.include_router(_r, prefix="/api/v1")


@app.get("/api/v1/health")
def v1_health():
    be = backend()
    return {"ok": True, "api": "v1", "store": be, "degraded": be != "postgres"}
