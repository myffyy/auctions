import json
import logging
from decimal import Decimal

import pytest
from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from auctions import database, observability
from auctions.config import get_settings
from auctions.schemas import SaleCreate
from auctions.services.sales import register_sale
from tests.test_sales_service import create_sale_context


def record_payload(record: logging.LogRecord) -> dict[str, object]:
    return json.loads(observability.JsonFormatter().format(record))


def test_request_id_is_returned_and_logged(test_app, caplog: pytest.LogCaptureFixture) -> None:
    with TestClient(test_app) as client, caplog.at_level(logging.INFO, logger="auctions"):
        response = client.get("/health", headers={"X-Request-ID": "req-abc-123"})

    assert response.status_code == 200
    assert response.headers["X-Request-ID"] == "req-abc-123"
    records = [r for r in caplog.records if getattr(r, "event", None) == "http_request"]
    payload = record_payload(records[-1])
    assert payload["request_id"] == "req-abc-123"
    assert payload["level"] == "INFO"
    assert payload["route"] == "/health"
    assert payload["method"] == "GET"
    assert payload["status"] == 200
    assert payload["result"] == "success"
    assert payload["duration_ms"] >= 0
    assert payload["timestamp"].endswith("Z")


def test_invalid_request_id_is_replaced(test_app) -> None:
    with TestClient(test_app) as client:
        response = client.get("/health", headers={"X-Request-ID": "bad id;$"})

    generated = response.headers["X-Request-ID"]
    assert generated != "bad id;$"
    assert len(generated) == 32


def test_unknown_route_is_logged_without_raw_path(
    test_app, caplog: pytest.LogCaptureFixture
) -> None:
    with TestClient(test_app) as client, caplog.at_level(logging.INFO, logger="auctions"):
        response = client.get("/missing/secret-path?token=fake-token-value")

    assert response.status_code == 404
    record = [r for r in caplog.records if getattr(r, "event", None) == "http_request"][-1]
    payload = record_payload(record)
    assert payload["route"] == "unmatched"
    assert payload["result"] == "client_error"
    assert "secret-path" not in json.dumps(payload)
    assert "fake-token-value" not in json.dumps(payload)


def test_error_metric_increments(test_app) -> None:
    errors = observability.HTTP_ERRORS.labels(method="GET", route="unmatched", **{"class": "4xx"})
    before = errors._value.get()
    with TestClient(test_app) as client:
        client.get("/missing")
    assert errors._value.get() == before + 1


def test_success_metrics_increment(test_app) -> None:
    requests = observability.HTTP_REQUESTS.labels(method="GET", route="/health", status="200")
    duration = observability.HTTP_DURATION.labels(method="GET", route="/health")
    before = requests._value.get()
    duration_before = duration._sum.get()
    with TestClient(test_app) as client:
        client.get("/health")
        client.get("/health")
    assert requests._value.get() == before + 2
    assert duration._sum.get() > duration_before


def test_redaction_masks_secret_keys_and_values() -> None:
    observability.register_secret("very-secret-token-42")
    payload = observability.redact(
        {
            "event": "login",
            "password": "plain-password",
            "session_secret": "plain-secret",
            "Authorization": "Bearer abc",
            "database_url": "postgresql+psycopg://user:db-pass@db:5432/app",
            "message": "failed with very-secret-token-42 and password=abc123",
            "nested": [{"token": "x"}, "https://u:p@example.org/path"],
        }
    )
    text = json.dumps(payload)
    assert "plain-password" not in text
    assert "plain-secret" not in text
    assert "Bearer abc" not in text
    assert "db-pass" not in text
    assert "very-secret-token-42" not in text
    assert "abc123" not in text
    assert "https://u:p@example.org/path" not in text
    assert payload["password"] == "***"
    assert payload["database_url"] == "***"


def test_formatter_masks_settings_secrets() -> None:
    settings = get_settings()
    observability.configure_logging("INFO")
    record = logging.LogRecord(
        "auctions",
        logging.ERROR,
        __file__,
        1,
        "failed to connect",
        (),
        None,
    )
    record.event = "db_error"
    record.detail = f"dsn=postgresql://u:{settings.admin_password}@{settings.session_secret}"
    raw = observability.JsonFormatter().format(record)
    assert settings.admin_password not in raw
    assert settings.session_secret not in raw
    assert "***" in raw
    parsed = json.loads(raw)
    assert parsed["event"] == "db_error"
    assert parsed["level"] == "ERROR"


def test_exception_log_contains_type_but_not_secret(
    test_app, caplog: pytest.LogCaptureFixture
) -> None:
    async def broken_health():
        raise RuntimeError("password=super-secret-value")

    test_app.add_api_route("/__boom", broken_health, methods=["GET"])
    route = test_app.router.routes[-1]
    try:
        with (
            TestClient(test_app, raise_server_exceptions=False) as client,
            caplog.at_level(logging.INFO, logger="auctions"),
        ):
            response = client.get("/__boom")
    finally:
        test_app.router.routes.remove(route)

    assert response.status_code == 500
    records = [r for r in caplog.records if getattr(r, "event", None) == "unhandled_error"]
    payload = record_payload(records[-1])
    assert payload["error_type"] == "RuntimeError"
    assert "super-secret-value" not in json.dumps(payload)


def test_failed_login_does_not_log_password(
    api_client: TestClient, caplog: pytest.LogCaptureFixture
) -> None:
    with caplog.at_level(logging.INFO, logger="auctions"):
        response = api_client.post(
            "/auth/login", json={"username": "nobody", "password": "wrong-password-777"}
        )
    assert response.status_code == 401
    records = [r for r in caplog.records if getattr(r, "event", None) == "auth_login"]
    payload = record_payload(records[-1])
    assert payload["result"] == "failure"
    assert payload["username"] == "nobody"
    assert "wrong-password-777" not in json.dumps(payload)


def test_ready_endpoint_reports_ready() -> None:
    from auctions.main import app

    with TestClient(app) as client:
        response = client.get("/ready")
    assert response.status_code == 200
    assert response.json() == {"status": "ready"}


def test_ready_endpoint_returns_503_when_database_unavailable(
    test_app, monkeypatch: pytest.MonkeyPatch
) -> None:
    from auctions import main

    monkeypatch.setattr(main, "check_readiness", lambda: False)
    with TestClient(test_app) as client:
        response = client.get("/ready")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def test_build_info_exposes_revision(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("RELEASE_REVISION", "abc123")
    assert observability.set_build_info() == "abc123"
    assert observability.APP_BUILD_INFO.labels(revision="abc123")._value.get() == 1


def test_sale_updates_business_metrics(db_session: Session) -> None:
    lot, buyer = create_sale_context(db_session)
    sales_before = observability.SALES_COMPLETED._value.get()
    commission_before = observability.COMMISSION_TOTAL._value.get()
    payload = SaleCreate(lot_id=lot.id, buyer_id=buyer.id, final_price=Decimal("1250.00"))

    register_sale(db_session, payload, commission_rate=Decimal("10.00"))

    assert observability.SALES_COMPLETED._value.get() == sales_before + 1
    assert observability.COMMISSION_TOTAL._value.get() == pytest.approx(commission_before + 125.0)


def test_readiness_failure_updates_state_metrics(monkeypatch: pytest.MonkeyPatch) -> None:
    class BrokenEngine:
        def connect(self):
            raise OperationalError("SELECT 1", {}, Exception("database is down"))

    monkeypatch.setattr(database, "engine", BrokenEngine())

    assert observability.check_readiness() is False
    assert observability.APP_READY._value.get() == 0
    assert observability.DB_UP._value.get() == 0
