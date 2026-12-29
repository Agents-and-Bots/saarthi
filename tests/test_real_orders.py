"""Real orders cost real money, so without REAL_ORDERS=true nothing may reach an order call."""

from typing import Any

import pytest
from mcp.client.oauth import InMemoryOAuthStore

from saarthi.config import Settings
from saarthi.db.models import Order
from saarthi.shops import (
    Account,
    CartPrice,
    Line,
    NotOrdered,
    Product,
    ZeptoShop,
    make_comparison_shop,
    make_shop,
    swiggy,
    zepto_calls,
)
from tests.fake_telegram import AMAN, DIDI, FakeTelegram
from tests.fake_zepto import ADDRESS, MILK, PretendZepto
from tests.helpers import ask_for, connect_account, rows

LINES = [Line(Product(MILK[0], MILK[1], "Milk", "500 ml", 50_00, 9), 1)]
PRICE = CartPrice(50_00, 19_65)
ORDER = {"confirmOrder": True, "userAddressId": ADDRESS}


@pytest.fixture
def fake() -> PretendZepto:
    return PretendZepto()


@pytest.fixture(autouse=True)
def no_switch_in_the_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("REAL_ORDERS", raising=False)


def _zepto(settings: Settings, fake: PretendZepto, monkeypatch: pytest.MonkeyPatch) -> ZeptoShop:
    """The shop that the bot really uses, but connected to the pretend Zepto."""
    shop = make_shop(settings)
    monkeypatch.setattr(shop, "_connect", fake.connect)
    return shop.for_account(Account(InMemoryOAuthStore(), ADDRESS))


async def test_zepto_cannot_order_by_default(
    fake: PretendZepto, monkeypatch: pytest.MonkeyPatch
) -> None:
    shop = _zepto(Settings(shop="zepto"), fake, monkeypatch)
    assert shop.can_order is False
    with pytest.raises(NotOrdered):
        await shop.place_order("r", LINES, PRICE)
    assert (fake.tools, fake.confirmed) == ([], 0)


async def test_zepto_can_order_only_with_the_switch(
    fake: PretendZepto, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("REAL_ORDERS", "true")
    assert _zepto(Settings(shop="zepto"), fake, monkeypatch).can_order is True


@pytest.mark.parametrize("real_orders", [False, True])
async def test_swiggy_can_never_order(real_orders: bool) -> None:
    shop = make_comparison_shop(Settings(shop="zepto", real_orders=real_orders))
    for one in (shop, shop.for_account(Account(InMemoryOAuthStore(), "im-home-1"))):
        assert one.can_order is False
        with pytest.raises(NotOrdered):
            await one.place_order("r", LINES, PRICE)


class _Recorder:
    def __init__(self) -> None:
        self.tools: list[str] = []

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        self.tools.append(name)


@pytest.mark.parametrize("arguments", [ORDER, {}, {"confirmOrder": None}, {"confirmOrder": 0}])
async def test_payment_tool_is_refused_without_the_switch(arguments: dict[str, Any]) -> None:
    session = _Recorder()
    with pytest.raises(NotOrdered):
        await zepto_calls.call_for_all(session, zepto_calls.PAYMENT_TOOL, arguments)
    assert session.tools == []


@pytest.mark.parametrize("tool", ["create_cod_order", "create_order", "checkout", "place_order"])
@pytest.mark.parametrize("allowed", [zepto_calls.ALLOWED_TOOLS, swiggy.ALLOWED_TOOLS])
async def test_other_order_tools_are_always_refused(tool: str, allowed: frozenset[str]) -> None:
    """Such as cash on delivery: also not when real orders are switched on."""
    session = _Recorder()
    with pytest.raises(NotOrdered):
        await zepto_calls.call_for_all(session, tool, ORDER, allowed_tools=allowed, can_order=True)
    assert session.tools == []


async def test_group_cannot_order_by_default(
    home: FakeTelegram, fake: PretendZepto, monkeypatch: pytest.MonkeyPatch
) -> None:
    home.app.bot_data["shop"] = _zepto(Settings(shop="zepto"), fake, monkeypatch)
    await connect_account(AMAN, shop="zepto", login="login", flat_address_id=ADDRESS)
    await ask_for(home, DIDI, "milk")
    assert "Zepto cart: ₹" in home.last_text
    assert "ordering is switched off" in home.last_text
    assert home.last_labels == ["Confirm order", "Change buyer", "Cancel"]
    await home.tap(AMAN, "cart:place:1:1")  # an old button, or a changed one
    assert "nothing was ordered" in home.last_answer
    assert (fake.confirmed, await rows(Order)) == (0, [])
