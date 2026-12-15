from decimal import Decimal

from fastapi.testclient import TestClient

from tests.test_sales_api import create_sale_payload


def test_sales_summary_is_empty_without_sales(admin_client: TestClient) -> None:
    response = admin_client.get("/sales/summary")

    assert response.status_code == 200
    assert response.json() == {
        "sales_count": 0,
        "total_sales": "0",
        "total_commission": "0",
    }


def test_sales_summary_aggregates_sales_and_commission(admin_client: TestClient) -> None:
    payload, _ = create_sale_payload(admin_client)
    created = admin_client.post("/sales", json=payload)
    assert created.status_code == 201

    response = admin_client.get("/sales/summary")

    assert response.status_code == 200
    summary = response.json()
    assert summary["sales_count"] == 1
    assert Decimal(summary["total_sales"]) == Decimal("1250.00")
    assert Decimal(summary["total_commission"]) == Decimal("125.00")


def test_sales_summary_requires_authentication(api_client: TestClient) -> None:
    response = api_client.get("/sales/summary")

    assert response.status_code == 401
