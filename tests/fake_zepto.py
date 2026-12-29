"""A pretend Zepto with a cart, a preview and orders, as the real one answered on 28 December 2026.

Its answer after a payment is a guess, because nobody has seen that yet. say_status() answers like
the real check_payment_status on 29 December 2026: only with a text, and without any data.
"""

import asyncio
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from types import SimpleNamespace
from typing import Any

from saarthi import clock

ADDRESS = "home-1"
PAY_LINK = "https://pay.zeptonow.com/abc"
MILK = ("v-milk", "s-milk", "Amrutha Milk | Pouch", "500 ml", 50_00)
TOAST = ("v-toast", "s-toast", "Chili Cheese Toast ", "1 pc", 133_00)
GEL = ("v-gel", "s-gel", "Dishwash Gel", "250 ml", 55_00)
PRODUCTS = {"milk": MILK, "toast": TOAST, "dishwash gel": GEL}
FEES = {"deliveryFee": 0, "packagingFee": 13_00, "taxes": None}
OTHER_FEES = [{"type": "RESTAURANT_FEE", "title": "Restaurant GST", "amount": 6_65}]


class PretendZepto:
    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.products = {row[0]: row for row in PRODUCTS.values()}
        self.cart: dict[tuple[str, str], int] = {}
        self.fees: dict[str, Any] = dict(FEES)
        self.other_fees: Any = OTHER_FEES
        self.taken_off = 0
        self.orders: list[dict[str, Any]] = []  # the newest one first
        self.payment: Any = "PENDING"
        self.preview_changes: dict[str, Any] = {}
        self.confirm_answer: Callable[[str], tuple[Any, str]] = _confirm
        self.fails: dict[str, Any] = {}  # by the tool: "refused", an exception, or seconds
        self.before: dict[str, Callable[[], Any]] = {}
        self.fails_when_closing = False
        self.delay = 0.0  # of every call
        self.address: str | None = None

    @asynccontextmanager
    async def connect(self, _: Any = None) -> AsyncIterator["PretendZepto"]:
        self.address = None
        yield self
        if self.fails_when_closing:
            raise RuntimeError("the connection broke")

    @property
    def confirmed(self) -> int:
        return sum(arguments.get("confirmOrder") is True for _, arguments in self.calls)

    @property
    def previews(self) -> int:
        return sum(arguments.get("confirmOrder") is False for _, arguments in self.calls)

    @property
    def tools(self) -> list[str]:
        return [name for name, _ in self.calls]

    async def call_tool(self, name: str, arguments: dict[str, Any]) -> Any:
        step = "confirm" if arguments.get("confirmOrder") else name
        self.calls.append((name, arguments))
        await asyncio.sleep(self.delay)
        if step in self.before:
            self.before[step]()
        failure = self.fails.get(step)
        if isinstance(failure, Exception):
            raise failure
        if failure == "refused":
            return SimpleNamespace(is_error=True, structured_content=None, content=[])
        answer = getattr(self, f"_{name}")(arguments)
        if isinstance(failure, int | float):  # it was done, but the answer is late
            await asyncio.sleep(failure)
        if failure == "lost":
            raise ConnectionError
        data, text = answer if isinstance(answer, tuple) else (answer, "")
        content = [SimpleNamespace(type="text", text=text)]
        return SimpleNamespace(is_error=False, structured_content=data, content=content)

    # --- What the tools do ---

    def _list_saved_addresses(self, _: Any) -> Any:
        home = {"id": ADDRESS, "label": "Home", "latitude": 12.5, "longitude": 77.5}
        return {"addresses": [home]}

    def _get_location_serviceability(self, _: Any) -> Any:
        return {}

    def _search_multiple_products(self, arguments: Any) -> Any:
        return {"sections": [{"query": q, "products": self._find(q)} for q in arguments["queries"]]}

    def _find(self, query: str) -> list[dict[str, Any]]:
        if query not in PRODUCTS:
            return []
        product_id, store_product_id, name, pack_size, price = self.products[PRODUCTS[query][0]]
        ids = {"productVariantId": product_id, "storeProductId": store_product_id}
        return [ids | {"name": name, "packSize": pack_size, "price": price, "availableQuantity": 9}]

    def _select_saved_address(self, arguments: Any) -> Any:
        self.address = arguments["addressId"]
        return {"success": True, "storeId": "store-1"}

    def _view_cart(self, _: Any) -> Any:
        assert self.address, "the address must be selected first"
        items = [
            {"productVariantId": ids[0], "storeProductId": ids[1], "quantity": quantity}
            for ids, quantity in self.cart.items()
        ]
        return {"items": items, "isEmpty": not items, "totalItems": sum(self.cart.values())}

    def _update_cart(self, arguments: Any) -> Any:
        assert self.address, "the address must be selected first"
        assert arguments["replaceCart"] is False
        for item in arguments["cartItems"]:
            ids = item["productVariantId"], item["storeProductId"]
            self.cart[ids] = item["quantity"]
            if not item["quantity"]:
                del self.cart[ids]
        return {"items": [], "isEmpty": not self.cart}

    def _create_online_payment_order(self, arguments: Any) -> Any:
        assert {k: v for k, v in arguments.items() if k != "confirmOrder"} == {
            "userAddressId": ADDRESS,
            "riderTip": 0,
            "useZeptoCash": False,
        }
        preview = self._preview() | self.preview_changes
        if not arguments["confirmOrder"]:
            return preview
        order_id = str(uuid.uuid4())
        self.add_order(order_id, preview["toPayAmount"], preview["items"])
        self.cart.clear()
        return self.confirm_answer(order_id)

    def _preview(self) -> dict[str, Any]:
        items = [
            {
                "productVariantId": ids[0],
                "storeProductId": ids[1],
                "name": self.products[ids[0]][2].strip(),
                "price": self.products[ids[0]][4],
                "quantity": quantity,
            }
            for ids, quantity in self.cart.items()
        ]
        total = sum(item["price"] * item["quantity"] for item in items) - self.taken_off
        others = self.other_fees if isinstance(self.other_fees, list) else []
        total += sum(fee or 0 for fee in self.fees.values()) + sum(f["amount"] for f in others)
        return {
            "isPreview": True,
            "items": items,
            "paymentMethod": "PAYMENT_LINK",
            "toPayAmount": total,
            "deliverable": True,
            "requiresConfirmation": True,
            "subTotal": 999_99,  # about the printed price, so it must not be used
            "discount": 88_88,
            "otherFees": self.other_fees,
            "deliveryAddress": {"id": self.address, "addressLine": "12 Secret Street"},
        } | self.fees

    def add_order(
        self, order_id: str, total: int, items: list[dict[str, Any]], **changes: Any
    ) -> dict[str, Any]:
        rows = [
            {
                "productName": item["name"],
                "packsize": self.products[item["productVariantId"]][3],
                "quantityOrdered": item["quantity"],
                "totalRefundAmount": 0,
            }
            for item in items
        ]
        order = {
            "id": order_id,
            "formattedStatus": "PACKING",
            "placedTime": clock.now().isoformat(),
            "grandTotalAmount": total,
            "totalRefundAmount": 0,
            "products": rows,
        } | changes
        self.orders.insert(0, order)
        return order

    def _list_order_history(self, arguments: Any) -> Any:
        entries = [
            {key: order[key] for key in ("id", "formattedStatus", "grandTotalAmount")}
            | {
                "productsNamesAndCounts": [
                    {"name": row["productName"], "count": row["quantityOrdered"]}
                    for row in order["products"]
                ]
            }
            for order in self.orders
        ]
        start = (arguments["pageNumber"] - 1) * arguments["limit"]
        return {"orders": entries[start : start + arguments["limit"]]}

    def _get_order_detail(self, arguments: Any) -> Any:
        [order] = [one for one in self.orders if one["id"] == arguments["orderId"]]
        return {**order, "orderId": order["id"], "shipments": [{"products": order["products"]}]}

    def _check_payment_status(self, arguments: Any) -> Any:
        assert arguments["poll"] is False
        if isinstance(self.payment, str):
            return {"orderId": arguments["orderId"], "paymentStatus": self.payment}
        return self.payment


def say_status(order_id: str, status: str) -> tuple[None, str]:
    text = (
        f"Payment is {status.lower()}.\n\nOrder ID: {order_id}\nCurrent Status: {status}\n\n"
        f'INSTRUCTION: Call check_payment_status with orderId: "{order_id}" and poll: true to '
        "monitor payment until completion."
    )
    return None, text


def _confirm(order_id: str) -> tuple[Any, str]:
    return {"orderId": order_id, "paymentLink": PAY_LINK}, ""
