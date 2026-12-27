"""Tests for the web API, which only has a health check."""

import pytest
from fastapi.testclient import TestClient

from saarthi.api.app import create_app
from saarthi.config import Settings


def test_health() -> None:
    response = TestClient(create_app()).get("/health")
    assert response.status_code == 200
    assert response.json()["status"] == "ok"


def test_removed_payment_address_does_not_exist() -> None:
    client = TestClient(create_app())
    assert client.post("/webhooks/payment", json={"order_id": 1}).status_code == 404


@pytest.mark.parametrize("address", ["/docs", "/redoc", "/openapi.json"])
def test_only_health_is_served(address: str) -> None:
    assert TestClient(create_app()).get(address).status_code == 404


def test_api_is_only_open_to_this_computer_by_default() -> None:
    assert Settings().api_host == "127.0.0.1"
