"""Smoke tests for FastAPI health and Samvaad cook/confirmation webhooks."""

from datetime import UTC, datetime, timedelta
from pathlib import Path

from fastapi.testclient import TestClient

from saarthi.api.app import create_app
from saarthi.db.database import get_session_factory, init_db
from saarthi.db.repository import HouseholdRepository


async def test_health_and_samvaad_inventory_check_webhook(tmp_path: Path) -> None:
    db_file = tmp_path / "test_saarthi.db"
    await init_db(f"sqlite+aiosqlite:///{db_file}")

    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await repo.get_or_create_household(telegram_chat_id=1001, name="Flat 402")
        await repo.record_purchase(
            household_id=household.id,
            display_name="Fortune Mustard Oil",
            quantity=2.0,
            unit="L",
            estimated_days_supply=14,
            price_inr=300.0,
            ordered_by="Aryan",
            purchased_at=datetime.now(UTC) - timedelta(days=2),
        )
        household_id = household.id

    client = TestClient(create_app())

    health = client.get("/health")
    assert health.status_code == 200
    assert health.json()["status"] == "ok"

    resp = client.post(
        "/webhooks/samvaad/inventory-check",
        json={
            "household_id": household_id,
            "items": [
                {"name": "sarson ka tel", "quantity": 1, "unit": "L"},
                {"name": "atta", "quantity": 5, "unit": "kg"},
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert [i["name"] for i in body["needed_items"]] == ["atta"]
    assert len(body["already_in_stock"]) == 1
    assert body["already_in_stock"][0]["inventory_display_name"] == "Fortune Mustard Oil"
    assert "Inform the cook" in body["spoken_hint"]


async def test_cook_call_complete_triggers_roommate_confirmation_call(tmp_path: Path) -> None:
    db_file = tmp_path / "test_saarthi_confirm.db"
    await init_db(f"sqlite+aiosqlite:///{db_file}")

    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await repo.get_or_create_household(telegram_chat_id=2002, name="Flat 501")
        await repo.upsert_member(
            household_id=household.id,
            telegram_user_id=777,
            name="Medhansh",
            preferred_language="hi-IN",
            phone="+919999999999",
        )
        await repo.record_purchase(
            household_id=household.id,
            display_name="Fortune Mustard Oil",
            quantity=2.0,
            unit="L",
            estimated_days_supply=14,
            price_inr=300.0,
            ordered_by="Medhansh",
            purchased_at=datetime.now(UTC) - timedelta(days=2),
        )
        household_id = household.id

    client = TestClient(create_app())
    resp = client.post(
        "/webhooks/samvaad/cook-call-complete",
        json={
            "household_id": household_id,
            "items": [
                {"name": "sarson ka tel", "quantity": 1, "unit": "L"},
                {"name": "atta", "quantity": 1, "unit": "5 kg"},
                {"name": "tamatar", "quantity": 1, "unit": "1 kg"},
            ],
        },
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["order_id"] is not None
    assert body["winning_platform"] == "swiggy_instamart"
    assert len(body["already_in_stock"]) == 1
    # Final confirmation call is triggered in the roommate's preferred language ("hi-IN")
    assert body["confirmation_call"]["language_code"] == "hi-IN"
    assert body["confirmation_call"]["call_type"] == "flatmate_confirmation"
