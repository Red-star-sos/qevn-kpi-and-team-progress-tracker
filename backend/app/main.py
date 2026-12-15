from contextlib import asynccontextmanager
import os
from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse, PlainTextResponse
from app.config import cors_origins, is_production
from app.middleware import ObservabilityMiddleware, RateLimitMiddleware, SecurityHeadersMiddleware, configure_logging
from app.services import metrics as metrics_svc
from app.services.jwks import published_jwks
from sqlalchemy import text
from app.api import assistant, attendance, auth, billing, collab, daily, files, forecasts, github, goals, organization, reports, tasks, workspace
from app.realtime import router as realtime_router
from app.api.deps import engine
from app.api.files import ensure_bucket_cors, s3_internal_client


configure_logging()


def _init_sentry() -> None:
    dsn = os.getenv("SENTRY_DSN", "").strip()
    if not dsn:
        return
    try:
        import sentry_sdk
        sentry_sdk.init(dsn=dsn, environment=os.getenv("QEVN_ENV", "production"), send_default_pii=False,
                        traces_sample_rate=float(os.getenv("SENTRY_TRACES_SAMPLE_RATE", "0")),
                        before_send=lambda event, hint: __import__("app.middleware", fromlist=["redact"]).redact(event))
    except Exception:
        pass        # observability must never stop the API from booting


_init_sentry()


@asynccontextmanager
async def lifespan(_app: FastAPI):
    try:
        ensure_bucket_cors()
    except Exception:
        pass        # object storage readiness is reported by /health/ready, not by process start
    yield


app = FastAPI(title="QEVN KPI & KRA Platform", lifespan=lifespan,
              docs_url=None if is_production() else "/docs", redoc_url=None, openapi_url=None if is_production() else "/openapi.json")
# order: last added is outermost. Observability wraps everything so even 429/CORS responses are logged.
app.add_middleware(RateLimitMiddleware)
app.add_middleware(SecurityHeadersMiddleware)
app.add_middleware(ObservabilityMiddleware)
app.add_middleware(
    CORSMiddleware,
    allow_origins=cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-Device-Id"],
    expose_headers=["Content-Disposition"],
)
app.include_router(auth.router)
app.include_router(attendance.router)
app.include_router(organization.router)
app.include_router(goals.router)
app.include_router(tasks.router)
app.include_router(daily.router)
app.include_router(reports.router)
app.include_router(forecasts.router)
app.include_router(files.router)
app.include_router(collab.router)
app.include_router(github.router)
app.include_router(assistant.router)
app.include_router(billing.router)
app.include_router(workspace.router)
app.include_router(realtime_router)


@app.get("/health")
async def health():
    return {"status": "ok", "service": "qevn-api"}


@app.get("/health/ready")
async def readiness():
    checks = {"db": "unknown", "redis": "unknown", "storage": "unknown"}
    ok = True
    try:
        async with engine.connect() as conn:
            await conn.execute(text("SELECT 1"))
        checks["db"] = "ok"
    except Exception:
        checks["db"] = "error"
        ok = False
    try:
        from redis.asyncio import Redis

        r = Redis.from_url(os.getenv("REDIS_URL", "redis://redis:6379/0"))
        await r.ping()
        await r.aclose()
        checks["redis"] = "ok"
    except Exception:
        checks["redis"] = "error"
        ok = False
    try:
        s3_internal_client().head_bucket(Bucket=os.getenv("S3_BUCKET", "qevn"))
        checks["storage"] = "ok"
    except Exception:
        checks["storage"] = "error"
        ok = False
    return JSONResponse(status_code=200 if ok else 503, content={"status": "ready" if ok else "degraded", "checks": checks})


@app.get("/.well-known/jwks.json")
async def jwks():
    """Public verification keys (rotation overlap included) so external services can validate QEVN-issued tokens."""
    return published_jwks()


@app.get("/metrics")
async def metrics_endpoint(request: Request):
    token = os.getenv("METRICS_TOKEN", "").strip()
    if token:
        if request.headers.get("authorization", "") != f"Bearer {token}":
            return JSONResponse(status_code=401, content={"detail": "Unauthorized"})
    elif is_production():
        return JSONResponse(status_code=404, content={"detail": "Not found"})
    return PlainTextResponse(await metrics_svc.render(engine), media_type="text/plain; version=0.0.4")
