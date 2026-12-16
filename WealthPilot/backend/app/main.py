import logging
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from app import __version__
from app.api.deps import current_family
from app.api.v1 import (
    ai,
    allocations,
    analytics,
    auth,
    family,
    goals,
    health,
    imports,
    nav,
    portfolio,
    projections,
    reports,
    schemes,
    sip,
)
from app.core.config import get_settings
from app.core.errors import ServiceError
from app.db.session import SessionLocal
from app.services import nav_service

settings = get_settings()


@asynccontextmanager
async def lifespan(_: FastAPI):
    """NAV jobs run inside this process, so any job still RUNNING at startup was interrupted."""
    try:
        with SessionLocal() as db:
            nav_service.fail_interrupted(db)
    except Exception:  # noqa: BLE001  (e.g. migrations not applied yet: readiness probe reports it)
        logging.getLogger("wealthpilot").warning(
            "could not clear interrupted NAV jobs", exc_info=True
        )
    yield


app = FastAPI(
    lifespan=lifespan,
    title="WealthPilot API",
    version=__version__,
    docs_url=None if settings.is_production else "/api/docs",
    openapi_url=None if settings.is_production else "/api/openapi.json",
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_origin_list,
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["Authorization", "Content-Type", "Idempotency-Key", "X-WP-Client"],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    resp = await call_next(request)
    h = resp.headers
    h.setdefault("X-Content-Type-Options", "nosniff")
    h.setdefault("X-Frame-Options", "DENY")
    h.setdefault("Referrer-Policy", "no-referrer")
    h.setdefault("Cross-Origin-Resource-Policy", "same-origin")
    h.setdefault("Permissions-Policy", "camera=(), microphone=(), geolocation=()")
    if request.url.path.startswith("/api/") and "cache-control" not in h:
        h["Cache-Control"] = (
            "no-store"  # financial data should not sit in a shared or browser cache
        )
    return resp


# Everything except health and the sign-in routes needs a signed-in caller, whether or not the endpoint asks for one.
PROTECTED = [Depends(current_family)]
app.include_router(health.router, prefix="/api/v1")
app.include_router(auth.router, prefix="/api/v1")
app.include_router(imports.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(family.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(schemes.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(portfolio.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(nav.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(analytics.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(projections.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(ai.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(reports.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(sip.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(goals.router, prefix="/api/v1", dependencies=PROTECTED)
app.include_router(allocations.router, prefix="/api/v1", dependencies=PROTECTED)


@app.exception_handler(ServiceError)
async def service_error_handler(request: Request, exc: ServiceError) -> JSONResponse:
    """RFC 7807 problem+json with a stable machine-readable `code`."""
    return JSONResponse(
        status_code=exc.status,
        media_type="application/problem+json",
        content={
            "type": f"about:blank#{exc.code}",
            "title": exc.message,
            "status": exc.status,
            "code": exc.code,
            "details": exc.details,
        },
    )
