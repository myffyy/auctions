"""Структурированные журналы, метрики Prometheus и проверка готовности."""

from __future__ import annotations

import asyncio
import contextvars
import json
import logging
import os
import re
import sys
import time
import uuid
from collections.abc import Mapping
from contextlib import suppress
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlsplit

from fastapi import Request
from fastapi.responses import JSONResponse
from prometheus_client import Counter, Gauge, Histogram, start_http_server
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError
from starlette.middleware.base import RequestResponseEndpoint
from starlette.responses import Response

from auctions.config import get_settings

REQUEST_ID_HEADER = "X-Request-ID"
_REQUEST_ID_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
_SECRET_KEY_RE = re.compile(
    r"(pass|secret|token|authorization|cookie|session|api[_-]?key|dsn|database_url)",
    re.IGNORECASE,
)
_URL_PASSWORD_RE = re.compile(r"([A-Za-z][A-Za-z0-9+.-]*://[^:/@\s]+:)[^@\s]+")
_INLINE_SECRET_RE = re.compile(
    r"(?i)\b(password|passwd|secret|token|authorization|api[_-]?key)\b\s*[=:]\s*\S+"
)
_REDACTED = "***"
_secret_values: set[str] = set()
request_id_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    "request_id", default=None
)

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "Total number of HTTP requests",
    ["method", "route", "status"],
)
HTTP_ERRORS = Counter(
    "http_request_errors_total",
    "Total number of HTTP error responses",
    ["method", "route", "class"],
)
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration in seconds",
    ["method", "route"],
    buckets=(0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10),
)
APP_BUILD_INFO = Gauge(
    "app_build_info",
    "Running application revision",
    ["revision"],
)
APP_READY = Gauge("app_ready", "1 if the application is ready to serve traffic")
DB_UP = Gauge("db_up", "1 if the database is reachable")
SALES_COMPLETED = Counter("auctions_sales_completed_total", "Completed sales")
COMMISSION_TOTAL = Counter("auctions_commission_total", "Total accrued commission")
SALES_AMOUNT_TOTAL = Counter("auctions_sales_amount_total", "Total amount of completed sales")


def register_secret(value: str | None) -> None:
    """Запомнить значение секрета, чтобы вычищать его из журналов."""

    if not value or len(value) < 6:
        return
    _secret_values.add(value)
    encoded = quote(value, safe="")
    if encoded != value:
        _secret_values.add(encoded)


def _register_setting_secrets() -> None:
    settings = get_settings()
    _secret_values.clear()
    register_secret(settings.session_secret)
    register_secret(settings.admin_password)
    register_secret(urlsplit(settings.database_url).password)


def redact_text(value: str) -> str:
    """Заменить секреты и пароли в строке на маску."""

    result = _URL_PASSWORD_RE.sub(rf"\1{_REDACTED}", value)
    result = _INLINE_SECRET_RE.sub(lambda match: f"{match.group(1)}={_REDACTED}", result)
    for secret in sorted(_secret_values, key=len, reverse=True):
        if secret in result:
            result = result.replace(secret, _REDACTED)
    return result


def redact(value: Any, *, key: str | None = None) -> Any:
    """Рекурсивно замаскировать секретные поля и значения."""

    if key is not None and _SECRET_KEY_RE.search(key):
        return _REDACTED
    if isinstance(value, Mapping):
        return {str(item_key): redact(item, key=str(item_key)) for item_key, item in value.items()}
    if isinstance(value, (list, tuple)):
        return [redact(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class JsonFormatter(logging.Formatter):
    """Представить запись журнала в виде одной JSON-строки."""

    _reserved = frozenset(logging.makeLogRecord({}).__dict__) | {"event", "message", "taskName"}

    def format(self, record: logging.LogRecord) -> str:
        timestamp = datetime.fromtimestamp(record.created, tz=UTC)
        payload: dict[str, Any] = {
            "timestamp": timestamp.isoformat(timespec="milliseconds").replace("+00:00", "Z"),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "event", None) or record.getMessage(),
        }
        for key, value in record.__dict__.items():
            if key not in self._reserved and not key.startswith("_"):
                payload[key] = value
        if record.args and "message" not in payload and "event" in record.__dict__:
            payload["message"] = record.getMessage()
        if record.exc_info and record.exc_info[0] is not None:
            payload["error_type"] = record.exc_info[0].__name__
        return json.dumps(redact(payload), ensure_ascii=False, default=str)


def configure_logging(level: str = "INFO") -> None:
    """Настроить единый JSON-вывод журналов приложения и uvicorn."""

    _register_setting_secrets()
    root = logging.getLogger()
    if not any(isinstance(handler.formatter, JsonFormatter) for handler in root.handlers):
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        root.addHandler(handler)
    root.setLevel(level.upper())
    for name in ("uvicorn", "uvicorn.error"):
        logger = logging.getLogger(name)
        logger.handlers.clear()
        logger.propagate = True
        logger.setLevel(level.upper())
    access = logging.getLogger("uvicorn.access")
    access.handlers.clear()
    access.propagate = False
    access.disabled = True
    # Alembic при fileConfig отключает существующие логгеры; возвращаем журнал приложения.
    app_logger = logging.getLogger("auctions")
    app_logger.disabled = False
    app_logger.propagate = True
    app_logger.setLevel(logging.NOTSET)


def get_logger(name: str = "auctions") -> logging.Logger:
    return logging.getLogger(name)


def set_build_info() -> str:
    revision = os.getenv("RELEASE_REVISION", "development")
    APP_BUILD_INFO.labels(revision=revision).set(1)
    return revision


def check_readiness() -> bool:
    """Проверить доступность БД и обновить метрики состояния."""

    from auctions.database import engine

    try:
        with engine.connect() as connection:
            connection.execute(text("SELECT 1"))
    except SQLAlchemyError as error:
        APP_READY.set(0)
        DB_UP.set(0)
        get_logger().warning(
            "readiness_check_failed",
            extra={
                "event": "readiness_check",
                "result": "failure",
                "error_type": type(error).__name__,
            },
        )
        return False
    APP_READY.set(1)
    DB_UP.set(1)
    return True


async def readiness_loop(interval: float = 15.0) -> None:
    while True:
        await asyncio.to_thread(check_readiness)
        await asyncio.sleep(interval)


def start_metrics_server(port: int, interval: float = 15.0) -> asyncio.Task[None] | None:
    """Запустить отдельный порт метрик и фоновую проверку готовности."""

    start_http_server(port)
    return asyncio.create_task(readiness_loop(interval)) if interval > 0 else None


def _request_id(request: Request) -> str:
    incoming = request.headers.get(REQUEST_ID_HEADER, "")
    if _REQUEST_ID_RE.fullmatch(incoming):
        return incoming
    return uuid.uuid4().hex


def _route_template(request: Request) -> str:
    route = request.scope.get("route")
    path = getattr(route, "path", None)
    return path if isinstance(path, str) else "unmatched"


def _result_for(status_code: int) -> str:
    if status_code < 400:
        return "success"
    if status_code < 500:
        return "client_error"
    return "server_error"


async def observe_request(request: Request, call_next: RequestResponseEndpoint) -> Response:
    """Добавить идентификатор запроса, журнал и метрики HTTP-запроса."""

    request_id = _request_id(request)
    token = request_id_var.set(request_id)
    started = time.perf_counter()
    status_code = 500
    response: Response
    try:
        response = await call_next(request)
        status_code = response.status_code
    except Exception as error:
        get_logger().error(
            "unhandled_error",
            extra={
                "event": "unhandled_error",
                "request_id": request_id,
                "route": _route_template(request),
                "result": "failure",
                "error_type": type(error).__name__,
            },
        )
        response = JSONResponse({"detail": "Внутренняя ошибка"}, status_code=500)
    finally:
        duration = time.perf_counter() - started
        method = request.method
        route = _route_template(request)
        result = _result_for(status_code)
        HTTP_REQUESTS.labels(method=method, route=route, status=str(status_code)).inc()
        HTTP_DURATION.labels(method=method, route=route).observe(duration)
        if status_code >= 400:
            HTTP_ERRORS.labels(
                method=method, route=route, **{"class": f"{status_code // 100}xx"}
            ).inc()
        get_logger().log(
            logging.WARNING if status_code >= 500 else logging.INFO,
            "http_request",
            extra={
                "event": "http_request",
                "request_id": request_id,
                "method": method,
                "route": route,
                "status": status_code,
                "result": result,
                "duration_ms": round(duration * 1000, 2),
            },
        )
        response.headers[REQUEST_ID_HEADER] = request_id
        request_id_var.reset(token)
    return response


async def shutdown_readiness_task(task: asyncio.Task[None] | None) -> None:
    if task is None:
        return
    task.cancel()
    with suppress(asyncio.CancelledError):
        await task
