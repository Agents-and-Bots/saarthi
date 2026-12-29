"""Tests for Zepto's cart and orders. Zepto is always a pretend one, so nothing can be ordered."""

import asyncio
import logging
from datetime import timedelta
from typing import Any

import pytest
from mcp.client.oauth import AuthorizationRequiredError, InMemoryOAuthStore

from saarthi import clock
from saarthi.bot.app import OLD_BUTTON, prepare
from saarthi.db.models import Cart, LedgerEntry, Order, OrderItem, ShopAccount
from saarthi.shops import (
    Account,
    AddressMissing,
    CartPrice,
    Line,
    LoginExpired,
    NotOrdered,
    OrderedProduct,
    OrderState,
    Product,
    SavedOrder,
    ShopOrder,
    ShopUnavailable,
    ZeptoShop,
    find_product_link,
    zepto,
    zepto_orders,
)
from tests import fake_zepto
from tests.conftest import Clock
from tests.fake_sarvam import add, item
from tests.fake_telegram import AMAN, BELA, DIDI, FakeTelegram, links_in
from tests.fake_zepto import (
    ADDRESS,
    FEES,
    GEL,
    MILK,
    PAY_LINK,
    TOAST,
    PretendZepto,
    say_status,
)
from tests.helpers import approve, connect_account, rows

ORDER_ID = "0b0b0b0b-1111-4222-8333-444444444444"
OTHER_ID = "0c0c0c0c-1111-4222-8333-444444444444"
EXAMPLE = CartPrice(233_00, 19_65)  # the real example: 2 x 50 + 133 + 13 + 6.65 = 252.65
IN_THE_WAY = {("other", "other-store"): 3}


def _line(row: tuple[Any, ...], packs: int) -> Line:
    product_id, store_product_id, name, pack_size, price = row
    return Line(Product(product_id, store_product_id, name.strip(), pack_size, price, 9), packs)


LINES = [_line(MILK, 2), _line(TOAST, 1)]


@pytest.fixture
def fake() -> PretendZepto:
    zepto_orders._logged.clear()
    return PretendZepto()


def _shop(fake: PretendZepto, address: str | None = ADDRESS) -> ZeptoShop:
    return ZeptoShop(Account(InMemoryOAuthStore(), address), fake.connect, can_order=True)


# --- The price ---


async def test_price_of_the_real_example(fake: PretendZepto) -> None:
    price = await _shop(fake).price_cart(LINES)
    assert price == EXAMPLE
    assert price.total_paise == 252_65
    assert fake.tools == [
        "select_saved_address",
        "view_cart",
        "update_cart",
        "view_cart",
        "create_online_payment_order",
        "update_cart",
    ]
    assert (fake.cart, fake.confirmed) == ({}, 0)


async def test_whatever_zepto_takes_off_is_the_discount(fake: PretendZepto) -> None:
    fake.taken_off = 30_00
    assert await _shop(fake).price_cart(LINES) == CartPrice(233_00, 19_65, 30_00)


async def test_two_lines_with_the_same_product(fake: PretendZepto) -> None:
    price = await _shop(fake).price_cart([_line(MILK, 1), _line(TOAST, 1), _line(MILK, 1)])
    assert price == EXAMPLE
    assert len(fake.calls[2][1]["cartItems"]) == 2


@pytest.mark.parametrize("nothing", [None, []])
async def test_fees_that_do_not_apply(fake: PretendZepto, nothing: Any) -> None:
    fake.fees = dict.fromkeys(FEES)
    fake.other_fees = nothing
    assert await _shop(fake).price_cart(LINES) == CartPrice(233_00, 0)


BAD_AMOUNTS: list[Any] = [-1, 1.5, "13", True, {}]
BAD_PREVIEWS: list[dict[str, Any]] = [
    {"isPreview": None},
    {"deliverable": False},
    {"deliverable": None},
    {"paymentMethod": "COD"},
    {"deliveryAddress": {"id": "office"}},
    {"deliveryAddress": None},
    {"items": None},
    {"items": []},
    {"items": ["x"]},
    {"toPayAmount": 252_65 + 1},  # more than everything in the list
    {"toPayAmount": 1},  # the discount would be larger than the items
    {"toPayAmount": None},
    {"otherFees": "x"},
    {"otherFees": ["x"]},
    {"otherFees": [{"type": "x"}]},
    *[{name: bad} for name in (*FEES, "toPayAmount") for bad in BAD_AMOUNTS],
    *[{"otherFees": [{"amount": bad}]} for bad in BAD_AMOUNTS],
]


@pytest.mark.parametrize("changes", BAD_PREVIEWS)
async def test_preview_that_is_not_clear_gives_no_total(
    fake: PretendZepto, changes: dict[str, Any]
) -> None:
    fake.preview_changes = changes
    price = await _shop(fake).price_cart(LINES)
    assert (price.items_paise, price.total_paise) == (233_00, None)
    assert price.problem.endswith(".")
    assert fake.cart == {}
    with pytest.raises(NotOrdered):
        await _shop(fake).place_order("r", LINES, EXAMPLE)
    assert fake.confirmed == 0


@pytest.mark.parametrize("name", [*FEES, "otherFees", "toPayAmount", "items", "deliverable"])
async def test_missing_field_gives_no_total(fake: PretendZepto, name: str) -> None:
    normal = fake._preview
    fake._preview = lambda: {k: v for k, v in normal().items() if k != name}
    assert (await _shop(fake).price_cart(LINES)).total_paise is None


@pytest.mark.parametrize("change", [{"price": 1}, {"quantity": 5}, {"storeProductId": "x"}])
async def test_other_items_in_the_preview(fake: PretendZepto, change: dict[str, Any]) -> None:
    normal = fake._preview

    def changed() -> dict[str, Any]:
        preview = normal()
        preview["items"][0] |= change
        return preview

    fake._preview = changed
    price = await _shop(fake).price_cart(LINES)
    assert price.total_paise is None
    assert price.problem


async def test_zepto_that_adds_fewer_packs(fake: PretendZepto) -> None:
    normal = fake._update_cart

    def add_one_less(arguments: Any) -> Any:
        normal(arguments)
        if fake.cart:
            fake.cart[MILK[:2]] = 1

    fake._update_cart = add_one_less
    price = await _shop(fake).price_cart(LINES)
    assert "did not put all these items" in price.problem
    assert (fake.previews, fake.cart) == (0, {})


async def test_items_from_two_stores(fake: PretendZepto) -> None:
    fake.fails["create_online_payment_order"] = "refused"
    price = await _shop(fake).price_cart(LINES)
    assert "cannot deliver them together" in price.problem
    assert fake.cart == {}


async def test_cart_that_is_not_empty_stays_as_it_is(fake: PretendZepto) -> None:
    fake.cart = dict(IN_THE_WAY)
    price = await _shop(fake).price_cart(LINES)
    assert (price.total_paise, price.items_in_the_way) == (None, 3)
    with pytest.raises(NotOrdered):
        await _shop(fake).place_order("r", LINES, EXAMPLE)
    assert fake.cart == IN_THE_WAY
    assert "update_cart" not in fake.tools


async def test_emptying_the_cart(fake: PretendZepto) -> None:
    fake.cart = dict(IN_THE_WAY) | {MILK[:2]: 1}
    await _shop(fake).empty_cart()
    assert fake.cart == {}
    await _shop(fake).empty_cart()  # nothing is in it any more
    assert fake.tools.count("update_cart") == 1


async def test_cart_that_does_not_get_empty(fake: PretendZepto) -> None:
    fake.cart = dict(IN_THE_WAY)
    fake._update_cart = lambda _: {}
    with pytest.raises(ShopUnavailable):
        await _shop(fake).empty_cart()


@pytest.mark.parametrize("answer", [None, "text", {}, {"items": None}, {"items": []}])
async def test_cart_that_cannot_be_read(fake: PretendZepto, answer: Any) -> None:
    fake._view_cart = lambda _: answer
    assert (await _shop(fake).price_cart(LINES)).total_paise is None
    assert "update_cart" not in fake.tools


async def test_address_that_zepto_does_not_select(fake: PretendZepto) -> None:
    fake._select_saved_address = lambda _: {"success": False}
    assert (await _shop(fake).price_cart(LINES)).total_paise is None
    assert fake.tools == ["select_saved_address"]


async def test_account_that_is_not_ready(fake: PretendZepto) -> None:
    for call in (_shop(fake, None).price_cart(LINES), _shop(fake, None).empty_cart()):
        with pytest.raises(AddressMissing):
            await call
    with pytest.raises(LoginExpired):
        await ZeptoShop(connect=fake.connect).price_cart(LINES)
    assert fake.calls == []


async def test_missing_right_means_signing_in_again(fake: PretendZepto) -> None:
    fake.fails["update_cart"] = AuthorizationRequiredError("x", reason="insufficient_scope")
    with pytest.raises(LoginExpired):
        await _shop(fake).price_cart(LINES)


async def test_price_is_kept_if_the_cart_is_not_emptied(fake: PretendZepto) -> None:
    normal = fake._update_cart

    def fill_only(arguments: Any) -> Any:
        if not arguments["cartItems"][0]["quantity"]:
            raise RuntimeError("secret")
        return normal(arguments)

    fake._update_cart = fill_only
    assert await _shop(fake).price_cart(LINES) == EXAMPLE
    assert (await _shop(fake).price_cart(LINES)).items_in_the_way == 3  # the same as others


@pytest.mark.parametrize("tool", ["view_cart", "update_cart", "create_online_payment_order"])
async def test_slow_cart_is_emptied_too(
    fake: PretendZepto, monkeypatch: pytest.MonkeyPatch, tool: str
) -> None:
    monkeypatch.setattr(zepto, "CART_SECONDS", 0.05)
    monkeypatch.setattr(zepto, "CLEAN_UP_SECONDS", 0.05)
    fake.fails[tool] = 0.1

    def is_fast_now() -> None:
        fake.fails.clear()

    asyncio.get_running_loop().call_later(0.06, is_fast_now)
    with pytest.raises(NotOrdered):
        await _shop(fake).place_order("r", LINES, EXAMPLE)
    assert (fake.confirmed, fake.orders) == (0, [])
    assert fake.cart == {}


async def test_two_flats_with_one_account_take_turns(fake: PretendZepto) -> None:
    shop = ZeptoShop(connect=fake.connect)
    store = InMemoryOAuthStore()
    flats = [shop.for_account(Account(store, ADDRESS)) for _ in range(4)]
    prices = await asyncio.gather(*(flat.price_cart(LINES) for flat in flats))
    assert prices == [EXAMPLE] * 4


async def test_flats_with_other_carts_never_mix_them(fake: PretendZepto) -> None:
    """Without the per-account lock, a flat sharing an account sees the other's items."""
    fake.delay = 0.001
    shop = ZeptoShop(connect=fake.connect)
    store = InMemoryOAuthStore()
    carts = [[_line(MILK, 1)], [_line(TOAST, 2)], [_line(GEL, 3)], LINES]
    flats = [shop.for_account(Account(store, ADDRESS)) for _ in carts]
    prices = await asyncio.gather(
        *(flat.price_cart(cart) for flat, cart in zip(flats, carts, strict=True))
    )
    items = [sum(line.price_paise for line in cart) for cart in carts]
    assert prices == [CartPrice(paise, 19_65) for paise in items]


# --- Ordering ---


async def test_order_and_its_link(fake: PretendZepto) -> None:
    answer = await _shop(fake).place_order("r", LINES, EXAMPLE)
    assert answer == ShopOrder(OrderState.UNPAID, fake.orders[0]["id"], PAY_LINK)
    assert (fake.confirmed, fake.previews, fake.cart) == (1, 1, {})


@pytest.mark.parametrize(
    "price", [CartPrice(233_00, 19_64), CartPrice(233_00, 20_65, 1_00), CartPrice(233_00, None)]
)
async def test_other_price_is_not_ordered(fake: PretendZepto, price: CartPrice) -> None:
    with pytest.raises(NotOrdered):
        await _shop(fake).place_order("r", LINES, price)
    assert (fake.confirmed, fake.cart) == (0, {})


STEPS = ["select_saved_address", "view_cart", "update_cart", "create_online_payment_order"]


@pytest.mark.parametrize("failure", ["refused", "lost", RuntimeError("x")])
@pytest.mark.parametrize("step", STEPS)
async def test_every_problem_before_the_order_means_not_ordered(
    fake: PretendZepto, step: str, failure: Any
) -> None:
    fake.fails[step] = failure
    with pytest.raises(NotOrdered):
        await _shop(fake).place_order("r", LINES, EXAMPLE)
    assert (fake.confirmed, fake.orders) == (0, [])


@pytest.mark.parametrize("failure", ["refused", "lost", RuntimeError("x"), 0.2])
async def test_every_problem_after_the_order_is_unclear(
    fake: PretendZepto, monkeypatch: pytest.MonkeyPatch, failure: Any
) -> None:
    monkeypatch.setattr(zepto, "ORDER_SECONDS", 0.05)
    fake.fails["confirm"] = failure
    with pytest.raises(ShopUnavailable) as raised:
        await _shop(fake).place_order("r", LINES, EXAMPLE)
    assert not isinstance(raised.value, NotOrdered)
    assert (fake.confirmed, fake.cart) == (1, {})


async def test_problems_after_the_answer_do_not_lose_it(fake: PretendZepto) -> None:
    fake.fails_when_closing = True

    def break_cart() -> None:
        fake.fails["update_cart"] = RuntimeError("x")

    fake.before["confirm"] = break_cart
    answer = await _shop(fake).place_order("r", LINES, EXAMPLE)
    assert answer.payment_link == PAY_LINK


OTHER_LINK = "https://api.razorpay.com/x"
PICTURE = "https://cdn.example.com/milk.PNG?size=2"
GOOD_ANSWERS: list[tuple[Any, str]] = [
    ({"orderId": ORDER_ID, "paymentLink": PAY_LINK}, ""),
    ({"order_id": ORDER_ID, "payment_url": PAY_LINK, "url": OTHER_LINK}, ""),
    ({"order": {"id": ORDER_ID, "items": [{"id": "x"}]}, "pay": {"paymentUrl": PAY_LINK}}, ""),
    ({"orderId": ORDER_ID, "url": OTHER_LINK}, f"Pay: {PAY_LINK} {PICTURE}"),
    ({"orderId": ORDER_ID, "message": "ok"}, f"Please pay here: {PAY_LINK}."),
    (None, f"✅ Order ID: {ORDER_ID}\n[Pay now]({PAY_LINK})"),
]
BAD_LINKS = [
    "https://[bad",
    "https://pay.example.com:99999999/a",
    "https://pay.example.com:8443/a",
    "https://zepto.example@evil.example/a",
    "https://evil.example\\@zepto.example/a",
    "https://127.0.0.1/a",
    "https://2130706433/a",
    "https://0x7f.0x1/a",
    "https://[::1]/a",
    "https://localhost/a",
    "https://pay.example.com/\u202ea",
    "https://",
]
WITHOUT_LINK: list[tuple[Any, str]] = [
    ({"orderId": ORDER_ID}, ""),
    ({"orderId": ORDER_ID, "paymentLink": "http://pay.example.com"}, ""),
    ({"orderId": ORDER_ID, "link": PAY_LINK, "url": PAY_LINK}, ""),
    ({"orderId": ORDER_ID, "paymentLink": PAY_LINK, "payment_url": OTHER_LINK}, ""),
    ({"orderId": ORDER_ID, "paymentLink": PICTURE}, PICTURE),
    *[({"orderId": ORDER_ID, "paymentLink": link}, link) for link in BAD_LINKS],
    ({"orderId": ORDER_ID}, f"{PAY_LINK} or {OTHER_LINK}"),
    ({"orderId": ORDER_ID, "paymentLink": PAY_LINK, "toPayAmount": 999_00}, ""),
]
WITHOUT_ID: list[tuple[Any, str]] = [
    (None, ""),
    ({}, PAY_LINK),
    ({"paymentLink": PAY_LINK, "id": ORDER_ID}, ""),
    ({"orderId": 5, "paymentLink": PAY_LINK}, ""),
    ({"orderId": "x" * 65, "paymentLink": PAY_LINK}, ""),
    ({"a": {"orderId": "1"}, "b": {"orderId": "2"}, "paymentLink": PAY_LINK}, ""),
    ({"isPreview": True, "orderId": ORDER_ID, "paymentLink": PAY_LINK}, ""),
]


@pytest.mark.parametrize(("data", "text"), GOOD_ANSWERS)
def test_answer_to_an_order(data: Any, text: str) -> None:
    order = zepto_orders.read_new_order(data, text, 252_65)
    assert order == ShopOrder(OrderState.UNPAID, ORDER_ID, PAY_LINK)


@pytest.mark.parametrize(("data", "text"), WITHOUT_LINK)
def test_answer_without_a_clear_link_keeps_the_order_id(data: Any, text: str) -> None:
    order = zepto_orders.read_new_order(data, text, 252_65)
    assert order == ShopOrder(OrderState.UNKNOWN, ORDER_ID)


@pytest.mark.parametrize(("data", "text"), WITHOUT_ID)
def test_answer_without_a_clear_id(data: Any, text: str) -> None:
    with pytest.raises(ShopUnavailable):
        zepto_orders.read_new_order(data, text, 252_65)


def test_only_names_and_types_of_an_answer_are_logged(caplog: pytest.LogCaptureFixture) -> None:
    caplog.set_level(logging.DEBUG)
    data = {"orderId": ORDER_ID, "paymentLink": PAY_LINK, "to": {"phone": "98", "12 Street": 1}}
    zepto_orders.read_new_order(data, "Secret Street", 252_65)
    assert "orderId: str" in caplog.text
    assert "phone: str" in caplog.text
    assert "pay.zeptonow.com" in caplog.text
    for secret in (ORDER_ID, "/abc", "98", "Street"):
        assert secret not in caplog.text


# --- Looking for an order ---

OTHER_PRODUCTS = [{"productName": "Milk", "quantityOrdered": 3}]


def _saved(time: Clock, **changes: Any) -> SavedOrder:
    products = tuple(
        OrderedProduct(line.product.product_id, line.product.name, line.product.pack_size, packs)
        for line, packs in zip(LINES, (2, 1), strict=True)
    )
    values = {"reference": "r", "created_at": time.time, "total_paise": 252_65}
    return SavedOrder(**values | {"products": products} | changes)


def _add(fake: PretendZepto, order_id: str = ORDER_ID, **changes: Any) -> dict[str, Any]:
    items = [
        {"name": "Amrutha Milk | Pouch", "productVariantId": MILK[0], "quantity": 2},
        {"name": "Chili Cheese Toast", "productVariantId": TOAST[0], "quantity": 1},
    ]
    return fake.add_order(order_id, 252_65, items, **changes)


@pytest.mark.parametrize(
    ("payment", "state"),
    [
        ("SUCCESS", OrderState.PLACED),
        ("FAILED", OrderState.PAYMENT_REFUSED),
        ("CANCELLED", OrderState.PAYMENT_REFUSED),
        ("PENDING", OrderState.UNPAID),
        ("PAID_MAYBE", OrderState.PAYMENT_UNCLEAR),
        ("", OrderState.PAYMENT_UNCLEAR),
        (None, OrderState.PAYMENT_UNCLEAR),
        ([], OrderState.PAYMENT_UNCLEAR),
        ({"success": True}, OrderState.PAYMENT_UNCLEAR),
        ({"status": "SUCCESS"}, OrderState.PAYMENT_UNCLEAR),  # maybe only the call worked
        ({"status": "FAILED"}, OrderState.PAYMENT_UNCLEAR),
        ({"payment": {"state": "SUCCESS"}}, OrderState.PAYMENT_UNCLEAR),
        ({"status": "SUCCESS", "paymentStatus": "PENDING"}, OrderState.UNPAID),
        ({"orderId": "another", "paymentStatus": "SUCCESS"}, OrderState.PAYMENT_UNCLEAR),
        (({"status": "SUCCESS"}, "Payment status: PENDING"), OrderState.UNPAID),
        (({"paymentStatus": "SUCCESS"}, "Payment status: PENDING"), OrderState.PAYMENT_UNCLEAR),
        ((None, "💳 Payment Status: SUCCESS"), OrderState.PLACED),
        ((None, "Status: SUCCESS"), OrderState.PAYMENT_UNCLEAR),
        ((None, "If the payment status is SUCCESS, tell the user."), OrderState.PAYMENT_UNCLEAR),
        (
            (None, "Payment status: SUCCESS\nPayment status: FAILED"),
            OrderState.PAYMENT_UNCLEAR,
        ),
    ],
)
async def test_only_a_successful_payment_is_an_order(
    fake: PretendZepto, time: Clock, payment: Any, state: OrderState
) -> None:
    _add(fake)
    fake.payment = payment
    answer = await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))
    assert (answer.state, answer.shop_order_id) == (state, ORDER_ID)
    assert fake.confirmed == 0


def _with_line(line: str) -> tuple[None, str]:
    return None, f"{say_status(ORDER_ID, 'SUCCESS')[1]}\n{line}"


@pytest.mark.parametrize(
    ("payment", "state"),
    [
        (say_status(ORDER_ID, "PENDING"), OrderState.UNPAID),
        (say_status(ORDER_ID, "SUCCESS"), OrderState.PLACED),
        (say_status(ORDER_ID.upper(), "SUCCESS"), OrderState.PLACED),
        (say_status(ORDER_ID, "FAILED"), OrderState.PAYMENT_REFUSED),
        (say_status(ORDER_ID, "CANCELLED"), OrderState.PAYMENT_REFUSED),
        (say_status(ORDER_ID, "ON_HOLD"), OrderState.PAYMENT_UNCLEAR),
        (say_status(ORDER_ID, "SUCCESS EXPECTED"), OrderState.PAYMENT_UNCLEAR),
        (say_status(ORDER_ID, ""), OrderState.PAYMENT_UNCLEAR),
        (say_status(OTHER_ID, "SUCCESS"), OrderState.PAYMENT_UNCLEAR),
        (_with_line(f"Order ID: {OTHER_ID}"), OrderState.PAYMENT_UNCLEAR),
        (_with_line("Current Status: PENDING"), OrderState.PAYMENT_UNCLEAR),
        (_with_line("Payment status: PENDING"), OrderState.PAYMENT_UNCLEAR),
        (_with_line("Payment status: not known yet"), OrderState.PAYMENT_UNCLEAR),
        (_with_line("Payment status: success"), OrderState.PLACED),
        ((None, "Current Status:\nSUCCESS"), OrderState.PAYMENT_UNCLEAR),
        ((None, "The current status: SUCCESS"), OrderState.PAYMENT_UNCLEAR),
        (({"status": "SUCCESS"}, "Payment is pending."), OrderState.PAYMENT_UNCLEAR),
    ],
)
async def test_payment_status_that_is_only_in_the_text(
    fake: PretendZepto, time: Clock, payment: Any, state: OrderState
) -> None:
    _add(fake)
    fake.payment = payment
    answer = await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))
    assert (answer.state, answer.shop_order_id) == (state, ORDER_ID)
    # The text asks to call the tool again with poll: true, but it is only data.
    asked = [arguments for name, arguments in fake.calls if name == "check_payment_status"]
    assert asked == [{"orderId": ORDER_ID, "poll": False}]


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("CANCELLED", OrderState.PAYMENT_REFUSED),
        ("DELIVERED", OrderState.DELIVERED),
        ("ON THE WAY", OrderState.PAYMENT_UNCLEAR),
        (None, OrderState.PAYMENT_UNCLEAR),
    ],
)
async def test_failed_payment_that_zepto_reports_as_an_error(
    fake: PretendZepto, time: Clock, status: Any, state: OrderState
) -> None:
    """Seen on 29 December 2026: an unpaid order was cancelled after about 12 minutes."""
    _add(fake, formattedStatus=status)
    fake.fails["check_payment_status"] = "refused"
    answer = await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))
    assert (answer.state, answer.shop_order_id) == (state, ORDER_ID)


async def test_refused_questions_say_nothing_about_an_order(
    fake: PretendZepto, time: Clock
) -> None:
    _add(fake, formattedStatus="CANCELLED")
    fake.fails |= {"check_payment_status": "refused", "get_order_detail": "refused"}
    with pytest.raises(ShopUnavailable):
        await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))


async def test_only_status_words_of_a_text_are_logged(
    fake: PretendZepto, time: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    _add(fake)
    for line in ("Payment status: ON_HOLD", "Payment status: call 98765 43210"):
        fake.payment = _with_line(line)
        await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))
    assert "status from Zepto: ON_HOLD / SUCCESS (NoneType)" in caplog.text
    assert "status from Zepto: SUCCESS / not one clear word (NoneType)" in caplog.text
    for private in ("98765", ORDER_ID, "INSTRUCTION"):
        assert private not in caplog.text


async def test_only_the_word_of_an_unknown_status_is_logged(
    fake: PretendZepto, time: Clock, caplog: pytest.LogCaptureFixture
) -> None:
    _add(fake)
    for status in ("ON_HOLD", "ON_HOLD", {"status": "SUCCESS"}, "call 98765 43210"):
        fake.payment = status
        await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))
    assert caplog.text.count("ON_HOLD") == 1  # not again every minute
    assert "status from Zepto: SUCCESS" in caplog.text
    assert "98765" not in caplog.text


@pytest.mark.parametrize(
    ("status", "state"),
    [
        ("DELIVERED", OrderState.DELIVERED),
        ("CANCELLED", OrderState.CANCELLED),
        ("Canceled", OrderState.CANCELLED),
        ("ON THE WAY", OrderState.PLACED),
        ("REFUNDED", OrderState.PLACED),
        (None, OrderState.PLACED),
    ],
)
async def test_status_of_a_paid_order(
    fake: PretendZepto, time: Clock, status: Any, state: OrderState
) -> None:
    _add(fake, formattedStatus=status)
    fake.payment = "REFUNDED"  # an unknown word, which is not asked for any more
    order = _saved(time, shop_order_id=ORDER_ID, is_placed=True)
    assert (await _shop(fake).find_order(order)).state == state
    assert "check_payment_status" not in fake.tools


async def test_paid_order_without_details(fake: PretendZepto, time: Clock) -> None:
    """Its total cannot be compared yet, so it has to wait."""
    fake.fails["get_order_detail"] = "refused"
    for payment, is_placed in (("SUCCESS", False), ("SUCCESS", True), ("PENDING", True)):
        fake.payment = payment
        with pytest.raises(ShopUnavailable):
            order = _saved(time, shop_order_id=ORDER_ID, is_placed=is_placed)
            await _shop(fake).find_order(order)
    answer = await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))
    assert answer.state == OrderState.UNPAID


@pytest.mark.parametrize("payment", ["PENDING", "FAILED", "CAPTURED", {"status": "SUCCESS"}])
async def test_delivery_proves_the_payment(fake: PretendZepto, time: Clock, payment: Any) -> None:
    order = _add(fake, formattedStatus="Delivered")
    fake.payment = payment
    saved = _saved(time, shop_order_id=ORDER_ID)
    assert (await _shop(fake).find_order(saved)).state == OrderState.DELIVERED
    order["grandTotalAmount"] += 1
    assert (await _shop(fake).find_order(saved)).state == OrderState.OTHER_TOTAL


@pytest.mark.parametrize("total", [252_64, 300_00, None, "25265"])
async def test_order_with_another_total(
    fake: PretendZepto, time: Clock, caplog: pytest.LogCaptureFixture, total: Any
) -> None:
    _add(fake, grandTotalAmount=total)
    fake.payment = "SUCCESS"
    for _ in range(2):
        answer = await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID))
        assert answer.state == OrderState.OTHER_TOTAL
    assert caplog.text.count("another total") == 1
    assert str(total) not in caplog.text


@pytest.mark.parametrize(
    ("changes", "state"),
    [
        ({}, OrderState.PLACED),
        ({"placedTime": -119}, OrderState.PLACED),
        ({"placedTime": -121}, OrderState.UNKNOWN),  # our clock may be wrong
        ({"placedTime": 16 * 60}, OrderState.UNKNOWN),
        ({"placedTime": -61 * 60}, OrderState.NOT_FOUND),
        ({"placedTime": 61 * 60}, OrderState.NOT_FOUND),
        ({"grandTotalAmount": 252_66}, OrderState.UNKNOWN),  # the same items
        ({"products": OTHER_PRODUCTS}, OrderState.UNKNOWN),  # the same total
        ({"products": []}, OrderState.UNKNOWN),
        ({"products": OTHER_PRODUCTS, "grandTotalAmount": 252_66}, OrderState.NOT_FOUND),
    ],
)
async def test_search_for_a_lost_order(
    fake: PretendZepto, time: Clock, changes: dict[str, Any], state: OrderState
) -> None:
    if "placedTime" in changes:
        placed_at = time.time + timedelta(seconds=changes["placedTime"])
        changes = {"placedTime": placed_at.astimezone().isoformat()}
    _add(fake, **changes)
    fake.payment = "SUCCESS"
    answer = await _shop(fake).find_order(_saved(time))
    assert answer.state == state
    assert answer.shop_order_id == (ORDER_ID if state == OrderState.PLACED else None)
    assert fake.confirmed == 0


@pytest.mark.parametrize(
    ("newer", "older", "state"),
    [
        (9, 0, OrderState.PLACED),
        (10, 1, OrderState.PLACED),  # on the second page
        (25, 0, OrderState.PLACED),
        (30, 0, OrderState.UNKNOWN),  # Saarthi reads 3 pages
    ],
)
async def test_history_with_several_pages(
    fake: PretendZepto, time: Clock, newer: int, older: int, state: OrderState
) -> None:
    for number in range(older):
        fake.add_order(f"older-{number}", 1_00, [])
    _add(fake)
    for number in range(newer):
        fake.add_order(f"newer-{number}", 1_00, [])
    fake.payment = "SUCCESS"
    assert (await _shop(fake).find_order(_saved(time))).state == state


async def test_long_history_is_only_read_until_it_is_old_enough(
    fake: PretendZepto, time: Clock
) -> None:
    long_ago = (time.time - timedelta(hours=2)).isoformat()
    for number in range(30):
        fake.add_order(f"older-{number}", 1_00, [], placedTime=long_ago)
    assert (await _shop(fake).find_order(_saved(time))).state == OrderState.NOT_FOUND
    assert fake.tools.count("list_order_history") == 1


async def test_several_orders_that_fit_are_never_guessed(fake: PretendZepto, time: Clock) -> None:
    _add(fake)
    _add(fake, "other-order")
    assert await _shop(fake).find_order(_saved(time)) == ShopOrder(OrderState.UNKNOWN)
    fake.payment = "SUCCESS"  # one of them is saved for another flat or for another try
    order = _saved(time, other_order_ids=frozenset({"other-order"}))
    assert (await _shop(fake).find_order(order)).shop_order_id == ORDER_ID


@pytest.mark.parametrize("placed_time", [None, "today", "2026-12-28T12:00:00", 5])
async def test_history_without_a_clear_time(
    fake: PretendZepto, time: Clock, placed_time: Any
) -> None:
    _add(fake, placedTime=placed_time)
    with pytest.raises(ShopUnavailable):
        await _shop(fake).find_order(_saved(time))


@pytest.mark.parametrize("answer", [None, {}, {"orders": ["x"]}, {"orders": [{"id": "1"}]}])
async def test_history_that_cannot_be_read(fake: PretendZepto, time: Clock, answer: Any) -> None:
    fake._list_order_history = lambda _: answer
    with pytest.raises(ShopUnavailable):
        await _shop(fake).find_order(_saved(time))


@pytest.mark.parametrize(
    ("total", "product", "refunds"),
    [
        (0, {}, {}),
        (None, {"totalRefundAmount": 50_00}, {}),
        (50_00, {"totalRefundAmount": 50_00}, {MILK[0]: 50_00}),
        (60_00, {"totalRefundAmount": 50_00}, {MILK[0]: 50_00}),  # the rest is for a fee
        (40_00, {"totalRefundAmount": 50_00}, {}),
        (50_00, {"totalRefundAmount": 50_00, "packsize": "1 ltr"}, {}),
        (50_00, {"totalRefundAmount": 50_00, "productName": "Bread"}, {}),
        (50_00, {"totalRefundAmount": "5000"}, {}),
        ("5000", {"totalRefundAmount": 50_00}, {}),
    ],
)
async def test_refund_only_counts_if_it_is_clear(
    fake: PretendZepto, time: Clock, total: Any, product: dict[str, Any], refunds: Any
) -> None:
    order = _add(fake, totalRefundAmount=total, formattedStatus="DELIVERED")
    order["products"][0] |= product
    answer = await _shop(fake).find_order(_saved(time, shop_order_id=ORDER_ID, is_placed=True))
    assert (answer.state, answer.refunds) == (OrderState.DELIVERED, refunds)


async def test_refund_for_one_of_two_equal_names(fake: PretendZepto, time: Clock) -> None:
    order = _add(fake, totalRefundAmount=50_00)
    order["products"][0]["totalRefundAmount"] = 50_00
    twice = tuple(OrderedProduct(i, "Amrutha Milk | Pouch", "500 ml", 1) for i in "ab")
    saved = _saved(time, shop_order_id=ORDER_ID, is_placed=True, products=twice)
    assert (await _shop(fake).find_order(saved)).refunds == {}


# --- In the group ---


@pytest.fixture
async def group(home: FakeTelegram, fake: PretendZepto) -> FakeTelegram:
    home.app.bot_data["shop"] = ZeptoShop(connect=fake.connect, can_order=True)
    await connect_account(AMAN, shop="zepto", login="login", flat_address_id=ADDRESS)
    return home


async def _open_cart(group: FakeTelegram) -> Cart:
    """Ask for the real example: 2 packs of milk and 1 toast, for 252.65."""
    amount = {"quantity": "2", "unit": "pack", "amount_words": "2 pack"}
    group.sarvam.will([add("toast", item("milk", **amount))])
    await group.write(DIDI, "please add toast and 2 pack milk")
    [cart] = await rows(Cart)
    return cart


async def _stages() -> list[str]:
    return [order.stage for order in await rows(Order)]


async def test_whole_order_in_the_group(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    cart = await _open_cart(group)
    assert (cart.total_paise, cart.fees_paise) == (252_65, 19_65)
    assert "Zepto cart: ₹252.65" in group.last_text
    assert fake.confirmed == 0
    await group.tap_label(AMAN, "Place order")
    assert f"please pay ₹252.65 here: {PAY_LINK}" in group.last_text
    assert (fake.confirmed, fake.cart) == (1, {})
    count = len(group.sent)
    await group.tick()
    assert (len(group.sent), await _stages()) == (count, ["payment_pending"])

    fake.payment = "SUCCESS"
    await group.tick()
    assert "Order placed. Aman paid ₹252.65." in group.last_text
    # 252.65 between 4 people is 63.1625, so the buyer pays the extra paisa.
    shares = [f"₹63.{paise}" for paise in (17, 16, 16, 16)]
    assert "Aman {} · Bela {} · Charu {} · Dev {}".format(*shares) in group.last_text
    await approve(group)
    fake.orders[0]["formattedStatus"] = "DELIVERED"
    await group.tick()
    assert "was delivered" in group.last_text

    fake.orders[0]["totalRefundAmount"] = fake.orders[0]["products"][0]["totalRefundAmount"] = 50_00
    time.forward(hours=2)
    await group.tick()
    assert "Zepto has paid back ₹50" in group.last_text
    assert fake.confirmed == 1


async def test_whole_order_if_the_payment_status_is_only_a_text(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    await _open_cart(group)
    fake.fails["get_order_detail"] = "refused"  # as the real Zepto while an order is not paid
    await group.tap_label(AMAN, "Place order")
    order_id = fake.orders[0]["id"]
    fake.payment = say_status(order_id, "PENDING")
    count = len(group.sent)
    for _ in range(3):
        time.forward(minutes=4)
        await group.tick()
    [order] = await rows(Order)
    assert (order.stage, order.shop_order_id, order.is_watched) == (
        "payment_pending",
        order_id,
        True,
    )
    assert group.texts_since(count) == []

    fake.payment = say_status(order_id, "SUCCESS")
    await group.tick()  # the total cannot be compared yet
    assert await _stages() == ["payment_pending"]
    fake.fails.clear()
    await group.tick()
    assert "Order placed. Aman paid ₹252.65." in group.last_text
    assert (await _stages(), fake.confirmed) == (["placed"], 1)


async def test_order_that_zepto_cancels_because_nobody_paid(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    fake.fails["check_payment_status"] = "refused"
    fake.orders[0]["formattedStatus"] = "CANCELLED"
    time.forward(minutes=12)
    await group.tick()
    assert await _stages() == ["payment_failed"]
    assert "please pay" not in group.last_text
    await group.tap_label(AMAN, "Try again")
    assert fake.confirmed == 1  # a new order still needs a new tap on Place order


async def test_only_the_buyers_tap_orders(group: FakeTelegram, fake: PretendZepto) -> None:
    await _open_cart(group)
    await group.tap_label(BELA, "Place order")
    assert "only Aman can do this" in group.last_answer
    assert fake.confirmed == 0


async def test_parallel_taps_order_once(group: FakeTelegram, fake: PretendZepto) -> None:
    cart = await _open_cart(group)
    data = f"cart:place:{cart.id}:{cart.version}"
    await asyncio.gather(*(group.tap(AMAN, data) for _ in range(5)))
    assert (fake.confirmed, await _stages()) == (1, ["payment_pending"])


async def test_new_price_between_the_check_and_the_order(
    group: FakeTelegram, fake: PretendZepto
) -> None:
    await _open_cart(group)
    previews = fake.previews

    def raise_fee() -> None:
        if fake.previews == previews + 2:  # the second one is the last before the order
            fake.fees["packagingFee"] = 20_00

    fake.before["create_online_payment_order"] = raise_fee
    await group.tap_label(AMAN, "Place order")
    assert (fake.confirmed, await _stages()) == (0, ["payment_failed"])
    assert "nothing was ordered for ₹252.65" in group.last_text
    assert group.last_labels == ["Try again", "Stop"]  # at once, not after 15 minutes
    fake.before.clear()
    await group.tap_label(AMAN, "Try again")
    assert "Zepto cart: ₹259.65" in group.last_text
    await group.tap_label(AMAN, "Place order")
    assert (fake.confirmed, await _stages()) == (1, ["payment_failed", "payment_pending"])


async def test_new_price_before_the_check(group: FakeTelegram, fake: PretendZepto) -> None:
    await _open_cart(group)
    fake.fees["packagingFee"] = 20_00
    await group.tap_label(AMAN, "Place order")
    assert (fake.confirmed, await _stages()) == (0, [])
    assert "₹259.65" in group.last_text


MILK_ID = "0d0d0d0d-1111-4222-8333-444444444444"


async def test_product_names_open_their_page(
    group: FakeTelegram, fake: PretendZepto, monkeypatch: pytest.MonkeyPatch
) -> None:
    milk, toast = (MILK_ID, "s-milk", "Fresh 🥛 Milk", "500 ml", 50_00), (*TOAST[:2], "Toast 🍞")
    monkeypatch.setitem(fake_zepto.PRODUCTS, "milk", milk)
    monkeypatch.setitem(fake_zepto.PRODUCTS, "toast", (*toast, "1 pc", 133_00))
    fake.products = {row[0]: row for row in fake_zepto.PRODUCTS.values()}
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    message = group.sent[-1]
    assert message["text"] == (
        "Your Zepto cart: ₹252.65\n\n"
        "Common: ₹233\n"
        "- toast: 1 x Toast 🍞, 1 pc – ₹133\n"
        "- milk: 2 x Fresh 🥛 Milk, 500 ml – ₹100\n\n"
        "Fees: ₹19.65\n\n"
        "Aman, please check this cart first. If it is right, please pay ₹252.65 here: "
        f"{PAY_LINK}\n"
        "If something is wrong, do not pay. Nothing is bought until somebody pays.\n"
        "I will say here when Zepto confirms the order."
    )
    # The ID of the toast is no real one, so it has no link. An emoji counts as two units.
    page = f"https://www.zepto.com/pn/item/pvid/{MILK_ID}"
    assert links_in(message) == {"Fresh 🥛 Milk": page}
    assert group.last_tagged == ["Aman"]
    assert "parse_mode" not in message
    assert message["link_preview_options"] == {"is_disabled": True}


@pytest.mark.parametrize(
    "product_id",
    [
        "",
        "v-milk",
        MILK_ID[:-1],
        f"{MILK_ID}0",
        f"{MILK_ID}\n",
        f"{MILK_ID}?next=https://evil.example",
        f"../{MILK_ID}",
        f"@evil.example/{MILK_ID}",
        MILK_ID.replace("0", "٠"),
    ],
)
def test_product_id_that_is_not_valid_gives_no_link(product_id: str) -> None:
    assert find_product_link("zepto", product_id) is None


def test_only_zepto_has_product_links() -> None:
    assert find_product_link("zepto", MILK_ID) == f"https://www.zepto.com/pn/item/pvid/{MILK_ID}"
    for shop in ("practice", "swiggy", ""):
        assert find_product_link(shop, MILK_ID) is None


@pytest.mark.parametrize("matches", [0, 1, 2])
async def test_lost_answer(
    group: FakeTelegram, fake: PretendZepto, time: Clock, matches: int
) -> None:
    await _open_cart(group)
    fake.fails["confirm"] = "lost"
    fake.payment = "SUCCESS"
    if matches != 1:
        normal = fake.add_order

        def add_orders(*args: Any) -> None:
            for number in range(matches):
                normal(f"order-{number}", *args[1:])

        fake.add_order = add_orders
    await group.tap_label(AMAN, "Place order")
    if matches == 1:
        assert await _stages() == ["placed"]
        assert (await rows(Order))[0].shop_order_id == fake.orders[0]["id"]
    else:
        assert await _stages() == ["needs_checking"]
        assert "Please look in the Zepto app" in group.last_text
    time.forward(minutes=16)
    await group.tick()
    assert await _stages() == [["payment_failed"], ["placed"], ["needs_checking"]][matches]
    assert fake.confirmed == 1


async def test_paid_order_with_another_total_is_never_split(
    group: FakeTelegram, fake: PretendZepto
) -> None:
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    fake.orders[0]["grandTotalAmount"] = 300_00
    fake.payment = "SUCCESS"
    count = len(group.sent)
    await group.tick()
    await group.tick()
    [text] = group.texts_since(count)
    assert text.startswith("Aman, Zepto says that the order for ₹252.65 was paid")
    assert "it shows another total. So I cannot split it" in text
    assert "Please do not order these items again" in text
    assert await _stages() == ["needs_checking"]
    assert await rows(LedgerEntry) == []


async def test_lost_answer_after_an_equal_order_that_is_saved(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    """The first order fits too, but it is known. So the lost one is the other one."""
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    time.forward(minutes=16)
    await group.tick()
    await group.tap_label(AMAN, "Try again")
    fake.fails["confirm"] = "lost"
    await group.tap_label(AMAN, "Place order")
    ids = [order.shop_order_id for order in await rows(Order)]
    assert ids == [fake.orders[1]["id"], fake.orders[0]["id"]]


async def test_lost_order_that_was_not_found(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    await _open_cart(group)
    fake.fails["confirm"] = "refused"
    await group.tap_label(AMAN, "Place order")
    assert group.last_labels == []
    time.forward(minutes=16)
    await group.tick()
    assert "Please look in the Zepto app first" in group.last_text
    assert group.last_labels == ["Try again", "Stop"]


async def test_answer_without_a_link_is_unclear_until_zepto_says_more(
    group: FakeTelegram, fake: PretendZepto
) -> None:
    fake.confirm_answer = lambda order_id: ({"orderId": order_id}, "")
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    [order] = await rows(Order)
    assert (order.stage, order.shop_order_id) == ("needs_checking", fake.orders[0]["id"])
    fake.payment = "SUCCESS"
    await group.tick()
    assert (await _stages(), fake.confirmed) == (["placed"], 1)
    assert "list_order_history" not in fake.tools


@pytest.mark.parametrize("payment", ["FAILED", "CANCELLED"])
async def test_payment_that_failed_and_then_worked(
    group: FakeTelegram, fake: PretendZepto, payment: str
) -> None:
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    fake.payment = payment
    await group.tick()
    assert "please do not use the old payment link any more" in group.last_text
    assert group.last_labels == ["Try again", "Stop"]
    assert await _stages() == ["payment_failed"]

    fake.payment = "SUCCESS"  # the buyer paid again with the same link
    await group.tap_label(AMAN, "Try again")
    assert "Order placed. Aman paid ₹252.65." in group.last_text
    assert (await _stages(), fake.confirmed) == (["placed"], 1)


async def test_late_payment_before_the_second_order(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    fake.payment = "FAILED"
    await group.tick()
    await group.tap_label(AMAN, "Try again")
    fake.payment = "SUCCESS"
    await group.tap_label(AMAN, "Place order")  # Zepto is asked again before a new order
    assert (await _stages(), fake.confirmed) == (["placed"], 1)


async def test_both_orders_are_paid(group: FakeTelegram, fake: PretendZepto, time: Clock) -> None:
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    fake.payment = "FAILED"
    await group.tick()
    await group.tap_label(AMAN, "Try again")
    await group.tap_label(AMAN, "Place order")
    count = len(group.sent)
    time.forward(minutes=1)
    fake.payment = "SUCCESS"
    await group.tick()
    assert (await _stages(), fake.confirmed) == (["placed", "placed"], 2)
    assert any("paid twice" in text for text in group.texts_since(count))


async def test_failed_payment_is_watched_for_a_day(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    fake.payment = "FAILED"
    time.forward(hours=23)
    await group.tick()
    assert (await rows(Order))[0].is_watched
    time.forward(hours=2)
    await group.tick()
    assert not (await rows(Order))[0].is_watched


async def test_unknown_payment_status_never_counts_as_paid(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    fake.payment = "AUTHORIZED"
    count = len(group.sent)
    time.forward(minutes=14)
    await group.tick()  # the buyer still has time, so nobody has to worry
    assert (len(group.sent), await _stages()) == (count, ["payment_pending"])
    time.forward(minutes=2)
    await group.tick()
    assert "gave no clear answer" in group.last_text
    for _ in range(3):
        time.forward(hours=10)
        await group.tick()
        assert await _stages() == ["needs_checking"]
    await group.tap(AMAN, "order:again:1")
    assert fake.confirmed == 1


@pytest.mark.parametrize("step", [*STEPS, "confirm", "after"])
async def test_stop_at_any_step_never_orders_twice(
    group: FakeTelegram, fake: PretendZepto, time: Clock, step: str
) -> None:
    await _open_cart(group)
    previews = fake.previews

    def stop() -> None:
        if fake.previews > previews or step == "confirm":
            raise asyncio.CancelledError

    if step == "after":
        fake.confirm_answer = lambda _: stop()  # the order exists, but nobody hears about it
    else:
        fake.before[step] = stop
    with pytest.raises(asyncio.CancelledError):
        await group.tap_label(AMAN, "Place order")
    fake.before.clear()
    fake.payment = "SUCCESS"
    await prepare(group.app)
    await group.tick()
    time.forward(minutes=16)
    await group.tick()
    is_ordered = step == "after"
    assert fake.confirmed <= 1
    assert len(fake.orders) == is_ordered
    if stages := await _stages():
        assert stages == ["placed" if is_ordered else "payment_failed"]


async def test_emptying_the_cart_is_only_for_the_buyer(
    group: FakeTelegram, fake: PretendZepto
) -> None:
    fake.cart = dict(IN_THE_WAY)
    cart = await _open_cart(group)
    assert "Aman, 3 items are already in the cart" in group.last_text
    assert "other" not in group.last_text
    assert group.last_labels == ["Empty the Zepto cart", "Change buyer", "Cancel"]
    await group.tap_label(BELA, "Empty the Zepto cart")
    assert "only Aman can do this" in group.last_answer
    await group.tap(AMAN, f"cart:place:{cart.id}:{cart.version}")
    assert fake.cart == IN_THE_WAY
    await group.tap_label(AMAN, "Empty the Zepto cart")
    assert fake.cart == {}
    assert "Zepto cart: ₹252.65" in group.last_text
    await group.tap(AMAN, f"emptycart:{cart.id}:{cart.version}")  # an old button
    assert "cart has changed" in group.last_answer
    [new] = await rows(Cart)
    fake.cart = dict(IN_THE_WAY)
    await group.tap(AMAN, f"emptycart:{new.id}:{new.version}")  # nobody was asked about this
    assert (fake.cart, fake.confirmed) == (IN_THE_WAY, 0)


@pytest.mark.parametrize("data", ["emptycart:1", "emptycart:1:1:1", "emptycart:x:1"])
async def test_unreadable_button(group: FakeTelegram, fake: PretendZepto, data: str) -> None:
    fake.cart = dict(IN_THE_WAY)
    await _open_cart(group)
    await group.tap(AMAN, data)
    assert (group.last_answer, fake.cart) == (OLD_BUTTON, IN_THE_WAY)


async def test_cart_that_cannot_be_emptied(group: FakeTelegram, fake: PretendZepto) -> None:
    fake.cart = dict(IN_THE_WAY)
    await _open_cart(group)
    fake.fails["update_cart"] = "refused"
    await group.tap_label(AMAN, "Empty the Zepto cart")
    assert fake.cart == IN_THE_WAY
    assert group.last_labels == ["Try again"]
    assert "milk" in group.last_text


async def test_items_that_zepto_cannot_deliver_together(
    group: FakeTelegram, fake: PretendZepto
) -> None:
    fake.fails["create_online_payment_order"] = "refused"
    cart = await _open_cart(group)
    assert "Maybe it cannot deliver them together" in group.last_text
    assert group.last_labels == ["Try again", "Change buyer", "Cancel"]
    await group.tap(AMAN, f"cart:place:{cart.id}:{cart.version}")
    assert "did not tell its fees" in group.last_answer
    fake.fails.clear()
    await group.tap_label(BELA, "Try again")
    assert "Zepto cart: ₹252.65" in group.last_text


async def test_old_login_must_sign_in_again(group: FakeTelegram, fake: PretendZepto) -> None:
    fake.fails["select_saved_address"] = AuthorizationRequiredError("", reason="insufficient_scope")
    await _open_cart(group)
    assert group.last_labels == ["Connect"]
    [account] = [one for one in await rows(ShopAccount) if one.shop == "zepto"]
    assert account.login_expires_at == clock.now()


async def test_only_a_few_real_previews_for_an_extra_item(
    group: FakeTelegram, fake: PretendZepto
) -> None:
    assert ZeptoShop.max_extra_tries <= 2
    fake.fees["packagingFee"] = 40_00
    await group.write(AMAN, "/regular milk; toast; dishwash gel")
    await _open_cart(group)
    assert fake.previews == 2  # the cart, and the cart with the dishwash gel
    assert fake.confirmed == 0


async def test_discount_and_fees_are_split_exactly(group: FakeTelegram, fake: PretendZepto) -> None:
    fake.taken_off = 10_01
    fake.payment = "SUCCESS"
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    await group.tick()
    [order] = await rows(Order)
    assert (order.total_paise, order.discount_paise) == (242_64, 10_01)
    assert sum(item.discount_paise for item in await rows(OrderItem)) == 10_01


async def test_two_flats_with_one_account_never_share_an_order(
    group: FakeTelegram, fake: PretendZepto, time: Clock
) -> None:
    """The other flat's order fits exactly, but it is already saved."""
    await _open_cart(group)
    await group.tap_label(AMAN, "Place order")
    known = frozenset({order.shop_order_id for order in await rows(Order)})
    fake.payment = "SUCCESS"
    other_flat = _saved(time, other_order_ids=known)
    assert (await _shop(fake).find_order(other_flat)).state == OrderState.NOT_FOUND
    assert (await _shop(fake).find_order(_saved(time))).state == OrderState.PLACED
