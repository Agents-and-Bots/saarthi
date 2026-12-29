"""Targeted tests for security and reliability hardening fixes."""

import asyncio
import logging
import os
import sqlite3
import stat
from decimal import Decimal
from pathlib import Path
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
import uvicorn
from mcp.client.oauth import InMemoryOAuthStore
from sqlalchemy import update

from saarthi import clock, main, orders
from saarthi.agent.quotes import read_amount
from saarthi.bot import accounts, ordering
from saarthi.bot.buttons import address_buttons
from saarthi.config import Settings
from saarthi.db import database
from saarthi.db.models import (
    Cart,
    CartStage,
    Household,
    Member,
    Order,
    OrderItem,
    OrderStage,
    Ownership,
)
from saarthi.logging_setup import setup_logging
from saarthi.logins import SavedLogin
from saarthi.money import divide_in_proportion, format_rupees
from saarthi.permissions import Refused
from saarthi.pricing.choosing import MAX_EXPLICIT_PACKS, Problem, Wish, choose, find_problem
from saarthi.shops import (
    Account,
    Address,
    OrderState,
    Product,
    ShopOrder,
    SignedIn,
    SignIn,
    ZeptoShop,
    is_safe_link,
    zepto,
    zepto_login,
    zepto_orders,
)
from tests.conftest import Clock
from tests.fake_telegram import AMAN, BELA, DIDI, FakeTelegram
from tests.fake_zepto import ADDRESS, MILK, PretendZepto
from tests.helpers import add_cook, ask_for, connect_account, rows

# --- 1. Secret/Token Redaction & Uvicorn Logging ---


def test_logging_redacts_all_configured_secrets_and_patterns(
    capsys: pytest.CaptureFixture[str],
) -> None:
    root = logging.getLogger()
    old_handlers, old_level = root.handlers[:], root.level
    try:
        setup_logging("bot-secret-1", "sarvam-key-2", "login-key-3", "swiggy-tok-4")
        assert logging.getLogger("sarvamai").level == logging.WARNING
        log = logging.getLogger("saarthi.test")
        log.warning(
            "secrets: bot-secret-1 sarvam-key-2 login-key-3 swiggy-tok-4 "
            "Authorization: Bearer eyJabc123 "
            "access_token=tok_a refresh_token='tok_r' "
            "api-subscription-key: sub_99 Cookie: sid=xyz "
            "https://localhost:8787/cb?code=oauth123&token=t456"
        )
        out = capsys.readouterr().err
        for secret in (
            "bot-secret-1",
            "sarvam-key-2",
            "login-key-3",
            "swiggy-tok-4",
            "eyJabc123",
            "tok_a",
            "tok_r",
            "sub_99",
            "sid=xyz",
            "oauth123",
            "t456",
        ):
            assert secret not in out
        assert "[bot token]" in out
        assert "[redacted]" in out
    finally:
        root.handlers[:] = old_handlers
        root.setLevel(old_level)


def test_settings_repr_hides_secrets() -> None:
    settings = Settings(
        sarvam_api_key="sk-sarvam-secret",
        telegram_bot_token="123:tg-secret",
        shop_login_key="fernet-secret",
        swiggy_mcp_token="swiggy-secret",
    )
    rendered = repr(settings)
    for secret in ("sk-sarvam-secret", "123:tg-secret", "fernet-secret", "swiggy-secret"):
        assert secret not in rendered


def test_uvicorn_uses_root_redacted_logging(monkeypatch: pytest.MonkeyPatch) -> None:
    called: dict[str, Any] = {}

    def fake_run(app: Any, **kwargs: Any) -> None:
        called.update(kwargs)

    monkeypatch.setattr(uvicorn, "run", fake_run)
    main._run_api(Settings())
    assert called["log_config"] is None


async def test_run_all_stops_work_if_bot_start_fails(monkeypatch: pytest.MonkeyPatch) -> None:
    events: list[str] = []

    class FakeBot:
        updater = Mock(start_polling=AsyncMock(), stop=AsyncMock())

        async def __aenter__(self) -> "FakeBot":
            return self

        async def __aexit__(self, *_: object) -> None:
            return None

        async def start(self) -> None:
            events.append("bot.start")
            raise RuntimeError("startup boom")

        async def stop(self) -> None:
            events.append("bot.stop")

    async def fake_start_work(_: Any) -> None:
        events.append("start_work")

    async def fake_stop_work(_: Any) -> None:
        events.append("stop_work")

    configs: list[dict[str, Any]] = []
    real_config = uvicorn.Config

    def capture_config(*args: Any, **kwargs: Any) -> Any:
        configs.append(kwargs)
        return real_config(*args, **kwargs)

    monkeypatch.setattr(main, "build_telegram_application", lambda _: FakeBot())
    monkeypatch.setattr(main, "start_work", fake_start_work)
    monkeypatch.setattr(main, "stop_work", fake_stop_work)
    monkeypatch.setattr(uvicorn, "Config", capture_config)

    with pytest.raises(RuntimeError, match="startup boom"):
        await main._run_all(Settings())
    assert configs and configs[0]["log_config"] is None
    assert events == ["start_work", "bot.start", "stop_work"]


# --- 2. OAuth Sign-In Safety, Port Leak & Lock Isolation ---


def test_zepto_sign_in_timeout_is_180_seconds() -> None:
    assert zepto_login.SIGN_IN_SECONDS == 180


async def test_zepto_start_sign_in_cancels_inner_task_cleanly(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    inner_cancelled = False

    async def fake_inner() -> InMemoryOAuthStore:
        nonlocal inner_cancelled
        try:
            await asyncio.sleep(60)
        except asyncio.CancelledError:
            inner_cancelled = True
            raise
        return InMemoryOAuthStore()

    async def fake_start() -> tuple[str, asyncio.Task[InMemoryOAuthStore]]:
        return "https://zepto.co.in/auth", asyncio.create_task(fake_inner())

    monkeypatch.setattr(zepto, "start_zepto_sign_in", fake_start)
    sign_in = await ZeptoShop().start_sign_in()
    # Cancel immediately before finish() has even yielded to inner task.
    sign_in.task.cancel()
    await asyncio.gather(sign_in.task, return_exceptions=True)
    await asyncio.sleep(0)
    assert inner_cancelled


async def test_zepto_cart_locks_are_isolated_per_account() -> None:
    root = ZeptoShop()
    a1 = root.for_account(Account(SavedLogin(1), ADDRESS))
    a1_again = root.for_account(Account(SavedLogin(1), ADDRESS))
    a2 = root.for_account(Account(SavedLogin(2), ADDRESS))

    assert a1._cart_lock is a1_again._cart_lock
    assert a1._cart_lock is not a2._cart_lock


async def test_connect_cancels_sign_in_task_when_telegram_send_fails(
    flat: FakeTelegram,
) -> None:
    inner_cancelled = False

    class FailingSendShop:
        key = "practice"
        name = "Practice shop"

        async def start_sign_in(self) -> SignIn:
            async def wait() -> SignedIn:
                nonlocal inner_cancelled
                try:
                    await asyncio.sleep(60)
                except asyncio.CancelledError:
                    inner_cancelled = True
                    raise
                return SignedIn("tok", "desc")

            return SignIn("http://localhost:8787/abc", asyncio.create_task(wait()))

    flat.app.bot_data["shop"] = FailingSendShop()
    flat.failing.add("sendMessage")
    await flat.write(BELA, "/connect")
    await asyncio.sleep(0)
    assert inner_cancelled
    assert not any(member.is_signing_in for member in await rows(Member))
    assert flat.app.bot_data.get("sign_ins", {}) == {}


async def test_connect_enforces_per_user_cooldown_and_warns_on_empty_description(
    flat: FakeTelegram, time: Clock
) -> None:
    sign_ins: list[asyncio.Future[SignedIn]] = []

    class QuickShop:
        key = "practice"
        name = "Practice shop"

        async def start_sign_in(self) -> SignIn:
            future: asyncio.Future[SignedIn] = asyncio.get_running_loop().create_future()
            sign_ins.append(future)
            return SignIn("http://localhost:8787/abc", asyncio.ensure_future(future))

    flat.app.bot_data["shop"] = QuickShop()
    await flat.write(BELA, "/connect")
    assert len(sign_ins) == 1

    # Immediate repeat hits cooldown.
    await flat.write(BELA, "/connect")
    assert len(sign_ins) == 1
    assert accounts.CONNECT_TOO_SOON in flat.last_text

    # After 30s, allowed again, and empty description triggers explicit warning.
    time.forward(seconds=31)
    await flat.write(BELA, "/connect")
    assert len(sign_ins) == 2
    sign_ins[-1].set_result(SignedIn("secret-tok", ""))
    await asyncio.sleep(0.05)
    assert "Warning:" in flat.last_text
    assert "did not return your account name" in flat.last_text


def test_address_buttons_hide_unsafe_address_labels() -> None:
    markup = address_buttons(
        7,
        [
            Address("a1", "Home"),
            Address("a2", "12 Secret Street"),
            Address("a3", "Flat 402"),
        ],
    )
    labels = [row[0].text for row in markup.inline_keyboard]
    assert labels == ["Home", "Address 2", "Address 3"]


# --- 3. Payment Link Validation & Unbounded Set ---


@pytest.mark.parametrize(
    "link",
    [
        "https://xn--zepto-9sa.com/pay",
        "https://pay.xn--p1ai/checkout",
        "https://evil.example/pay",
        "https://zeptonow.com.evil.com/pay",
    ],
)
def test_is_safe_link_rejects_punycode_and_non_allowlisted_domains(link: str) -> None:
    assert not is_safe_link(link, zepto_orders.ZEPTO_PAYMENT_DOMAINS)
    if "xn--" in link:
        assert not is_safe_link(link)


def test_zepto_find_link_accepts_allowlisted_and_rejects_arbitrary_text_urls() -> None:
    order_id = "0b0b0b0b-1111-4222-8333-444444444444"
    ok = zepto_orders.read_new_order(
        {"orderId": order_id, "paymentLink": "https://api.razorpay.com/v1/pay/abc"},
        "",
        250_00,
    )
    assert ok == ShopOrder(OrderState.UNPAID, order_id, "https://api.razorpay.com/v1/pay/abc")

    # Arbitrary external URL in structured field or unstructured text falls back to UNKNOWN.
    untrusted_structured = zepto_orders.read_new_order(
        {"orderId": order_id, "paymentLink": "https://phish.example.com/pay"},
        "",
        250_00,
    )
    assert untrusted_structured == ShopOrder(OrderState.UNKNOWN, order_id)

    untrusted_text = zepto_orders.read_new_order(
        {"orderId": order_id},
        "Please pay here: https://phish.example.com/pay",
        250_00,
    )
    assert untrusted_text == ShopOrder(OrderState.UNKNOWN, order_id)


def test_zepto_orders_logged_cache_is_bounded() -> None:
    zepto_orders._logged.clear()
    for i in range(zepto_orders._MAX_LOGGED_ENTRIES + 50):
        zepto_orders._log_once(f"order-{i}", "msg")
    assert len(zepto_orders._logged) == zepto_orders._MAX_LOGGED_ENTRIES
    zepto_orders._logged.clear()


# --- 4. LLM Quantity Stuffing Cap ---


def test_quotes_caps_digitless_and_unquoted_pack_quantities() -> None:
    # Digitless quote cannot stuff 1000 packs.
    assert (
        read_amount(
            {"name": "milk", "quantity": "1000", "unit": "pack", "amount_words": "please"},
            "please add milk",
        )
        is None
    )
    assert (
        read_amount(
            {"name": "milk", "quantity": "21", "unit": "piece", "amount_words": "many"},
            "add many milk",
        )
        is None
    )
    # Digitless dozen capped at 24.
    assert read_amount(
        {"name": "egg", "quantity": "24", "unit": "piece", "amount_words": "two dozen"},
        "get two dozen eggs",
    ) == (Decimal("24"), "piece")
    assert (
        read_amount(
            {"name": "egg", "quantity": "36", "unit": "piece", "amount_words": "several dozen"},
            "get several dozen eggs",
        )
        is None
    )
    # Explicit digits with unit="pack" require "pack" in quoted_units when > 20.
    assert (
        read_amount(
            {"name": "milk", "quantity": "30", "unit": "pack", "amount_words": "30"},
            "add 30 milk",
        )
        is None
    )
    assert read_amount(
        {"name": "milk", "quantity": "30", "unit": "pack", "amount_words": "30 packs"},
        "add 30 packs milk",
    ) == (Decimal("30"), "pack")


def test_choosing_enforces_hard_pack_cap() -> None:
    milk = Product(MILK[0], MILK[1], MILK[2], MILK[3], MILK[4], available=100)
    ok = choose([milk], Wish("milk", Decimal(MAX_EXPLICIT_PACKS), "pack", people=2))
    assert ok is not None and ok.packs == MAX_EXPLICIT_PACKS

    too_many = Wish("milk", Decimal(MAX_EXPLICIT_PACKS + 1), "pack", people=2)
    assert choose([milk], too_many) is None
    assert find_problem([milk], too_many) == Problem.TOO_LARGE


# --- 5. Order Guards, SQLite Hardening, Money Math & .env.example ---


async def test_order_domain_guards_and_payment_link_clearing(flat: FakeTelegram) -> None:
    await connect_account(AMAN)
    await add_cook(flat, AMAN, DIDI)
    await ask_for(flat, DIDI, "atta")
    [cart] = await rows(Cart)
    members = {m.telegram_user_id: m for m in await rows(Member)}
    aman, bela = members[AMAN["id"]], members[BELA["id"]]

    # Non-buyer cannot cancel_cart at the domain layer.
    async with database.get_session_factory().begin() as session:
        assert not await orders.cancel_cart(session, cart.id, cart.version, by=bela)
        assert await orders.cancel_cart(session, cart.id, cart.version, by=aman)

    # _get_failed guards missing order, wrong household, and non-buyer.
    async with database.get_session_factory().begin() as session:
        with pytest.raises(Refused):
            await orders._get_failed(session, 999_999, aman.household_id, buyer_id=aman.id)

        other_flat = Household(telegram_group_id=-999999, name="Other Flat")
        session.add(other_flat)
        await session.flush()
        order = Order(
            household_id=aman.household_id,
            cart_id=cart.id,
            buyer_id=aman.id,
            shop="practice",
            reference="ref-1",
            items_paise=100_00,
            fees_paise=0,
            discount_paise=0,
            total_paise=100_00,
            stage=OrderStage.PAYMENT_FAILED,
            payment_link="https://pay.zeptonow.com/secret-link",
            created_at=clock.now(),
        )
        session.add(order)
        await session.flush()
        session.add(
            OrderItem(
                order_id=order.id,
                name="atta",
                ownership=Ownership.COMMON,
                requested_by="Didi",
                product_id="p1",
                product_name="Atta",
                pack_size="5 kg",
                packs=1,
                price_paise=100_00,
                discount_paise=0,
                expected_days=14,
            )
        )
        await session.flush()
        order_id = order.id

        with pytest.raises(Refused):
            await orders._get_failed(session, order_id, other_flat.id, buyer_id=aman.id)
        with pytest.raises(Refused):
            await orders._get_failed(session, order_id, aman.household_id, buyer_id=bela.id)

    # Reaching PLACED clears Order.payment_link.
    await orders._save_answer(order_id, ShopOrder(OrderState.PLACED, "shop-ord-1"))
    async with database.get_session_factory()() as session:
        saved = await session.get(Order, order_id)
        assert saved is not None
        assert saved.stage == OrderStage.PLACED
        assert saved.payment_link is None


async def test_empty_cart_tapped_checks_24h_cart_expiry(
    flat: FakeTelegram, time: Clock, monkeypatch: pytest.MonkeyPatch
) -> None:
    await connect_account(AMAN)
    await add_cook(flat, AMAN, DIDI)
    await ask_for(flat, DIDI, "atta")
    [cart] = await rows(Cart)
    async with database.get_session_factory().begin() as session:
        await session.execute(
            update(Cart)
            .where(Cart.id == cart.id)
            .values(fees_paise=None, total_paise=None, stage=CartStage.OPEN)
        )

    emptied = False
    shop = flat.app.bot_data["shop"]

    async def spy_empty_cart() -> None:
        nonlocal emptied
        emptied = True

    monkeypatch.setattr(shop, "empty_cart", spy_empty_cart)
    time.forward(hours=25)
    await flat.tap(AMAN, f"emptycart:{cart.id}:{cart.version}")
    assert not emptied
    assert orders.CART_CHANGED in flat.last_answer
    assert (await rows(Cart))[0].stage == CartStage.CANCELLED


async def test_sqlite_wal_busy_timeout_and_0600_permissions(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    db_file = tmp_path / "hardened.db"
    monkeypatch.setattr(database, "_engine", None)
    monkeypatch.setattr(database, "_session_factory", None)
    await database.init_db(f"sqlite+aiosqlite:///{db_file}")
    try:
        mode = stat.S_IMODE(os.stat(db_file).st_mode)
        assert mode == 0o600
        conn = sqlite3.connect(db_file)
        try:
            journal_mode = conn.execute("PRAGMA journal_mode").fetchone()[0]
            assert journal_mode.lower() == "wal"
        finally:
            conn.close()
        async with database.get_engine().connect() as async_conn:
            timeout = (await async_conn.exec_driver_sql("PRAGMA busy_timeout")).scalar_one()
            assert timeout == 10000
    finally:
        await database.get_engine().dispose()


def test_money_negative_formatting_and_zero_proportion_guard() -> None:
    assert format_rupees(-50) == "-₹0.50"
    assert format_rupees(-150) == "-₹1.50"
    assert format_rupees(-500) == "-₹5"
    assert divide_in_proportion(0, [0, 0]) == [0, 0]
    with pytest.raises(ValueError):
        divide_in_proportion(10, [0, 0])


def test_env_example_warns_about_live_zepto_and_keeps_swiggy_vars() -> None:
    text = Path(".env.example").read_text(encoding="utf-8")
    assert "search only" not in text.lower()
    assert "places real orders" in text.lower()
    assert "SWIGGY_MCP_ENABLED" in text
    assert "SWIGGY_MCP_URL" in text
    assert "SWIGGY_MCP_TOKEN" in text


# Unused import guard: ensure ordering module is exercised.
assert hasattr(ordering, "empty_cart_tapped")
assert PretendZepto is not None
