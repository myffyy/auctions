import asyncio
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from starlette.middleware.sessions import SessionMiddleware

from auctions.config import get_settings
from auctions.observability import (
    check_readiness,
    configure_logging,
    get_logger,
    observe_request,
    set_build_info,
    shutdown_readiness_task,
    start_metrics_server,
)
from auctions.routers.catalog import router as catalog_router
from auctions.routers.participants import router as participants_router
from auctions.routers.sales import router as sales_router
from auctions.routers.web import router as web_router

logger = get_logger()


@asynccontextmanager
async def lifespan(_: FastAPI) -> AsyncIterator[None]:
    settings = get_settings()
    configure_logging(settings.log_level)
    revision = set_build_info()
    logger.info(
        "application_startup",
        extra={
            "event": "application_startup",
            "revision": revision,
            "result": "success",
        },
    )
    probe_task = None
    if settings.metrics_port is not None:
        probe_task = start_metrics_server(settings.metrics_port, settings.readiness_probe_interval)
        if settings.readiness_probe_interval == 0:
            await asyncio.to_thread(check_readiness)
    try:
        yield
    finally:
        await shutdown_readiness_task(probe_task)
        logger.info("application_shutdown", extra={"event": "application_shutdown"})


app = FastAPI(
    title="Auctions API",
    description="HTTP API для учёта аукционов и продаж лотов",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    SessionMiddleware, secret_key=get_settings().session_secret, same_site="lax", https_only=False
)
app.mount("/static", StaticFiles(directory="src/auctions/static"), name="static")

app.include_router(participants_router)
app.include_router(catalog_router)
app.include_router(sales_router)
app.include_router(web_router)


@app.middleware("http")
async def redirect_unauthenticated_pages(request: Request, call_next):
    """При открытии защищённого адреса в браузере показать страницу входа."""

    response = await call_next(request)
    if (
        request.method == "GET"
        and response.status_code == 401
        and "text/html" in request.headers.get("accept", "")
    ):
        return RedirectResponse("/login", status_code=303)
    return response


@app.get("/version", tags=["service"])
def version() -> dict[str, str]:
    return {"revision": os.getenv("RELEASE_REVISION", "development")}


@app.get("/health", tags=["service"])
def health() -> dict[str, str]:
    """Сообщить, что HTTP-приложение работает."""

    return {"status": "ok"}


@app.get("/ready", tags=["service"])
def ready() -> JSONResponse:
    """Сообщить, что приложение может обслуживать запросы и видит БД."""

    if not check_readiness():
        return JSONResponse({"status": "unavailable"}, status_code=503)
    return JSONResponse({"status": "ready"})


@app.middleware("http")
async def add_instance_header(request: Request, call_next):
    """Идентификатор экземпляра приложения в ответе (доп. задание)."""
    import os

    response = await call_next(request)
    response.headers["X-Instance"] = os.getenv("HOSTNAME", "unknown")
    return response


@app.middleware("http")
async def observe_requests(request: Request, call_next):
    """Журнал и метрики каждого HTTP-запроса с идентификатором запроса."""

    return await observe_request(request, call_next)
