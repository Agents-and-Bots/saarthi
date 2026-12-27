"""Asks the shop for products and prices. Nothing here uses the database."""

from collections import Counter
from dataclasses import dataclass, field, replace

from langchain_core.language_models import BaseChatModel

from saarthi.pricing.choosing import Problem, Wish, choose, find_problem
from saarthi.pricing.matching import find_matches
from saarthi.shops import CartPrice, Line, Product, Shop

MAX_EXTRA_TRIES = 6  # so that a long list of regular items does not mean many calls


@dataclass(frozen=True)
class ExtraItem:
    """A regular item that is added because it lowers the fees."""

    wish: Wish
    line: Line
    saved_fees_paise: int
    cart_price: CartPrice  # of the whole cart with this item


@dataclass(frozen=True)
class Offer:
    lines: dict[int, Line]  # by the ID of the cart item; items that were not found are missing
    price: CartPrice
    extra: ExtraItem | None = None
    problems: dict[int, Problem] = field(default_factory=dict)  # why items are missing


async def make_offer(
    shop: Shop,
    chat_model: BaseChatModel | None,
    wishes: dict[int, Wish],
    common_ids: set[int],
    regular_items: list[Wish],
) -> Offer:
    """Choose a product for each wish and price them together.

    Regular items are what may be added to avoid a fee. That only happens if a common item was
    found, because the whole flat pays for the extra item.
    """
    products = await _search(shop, chat_model, list(wishes.values()))
    lines, problems = _choose_lines(products, wishes)
    if not lines:
        return Offer({}, CartPrice(0, 0), None, problems)
    price = await shop.price_cart(list(lines.values()))
    if price.fees_paise and regular_items and common_ids & lines.keys():
        extra = await _find_extra(shop, chat_model, lines, price.fees_paise, regular_items)
        if extra:
            return Offer(lines, extra.cart_price, extra, problems)
    return Offer(lines, price, None, problems)


async def _search(
    shop: Shop, chat_model: BaseChatModel | None, wishes: list[Wish]
) -> dict[str, list[Product]]:
    names = list(dict.fromkeys(wish.name for wish in wishes))  # each name once
    return await find_matches(chat_model, await shop.search(names))


def _choose_lines(
    products: dict[str, list[Product]], wishes: dict[int, Wish]
) -> tuple[dict[int, Line], dict[int, Problem]]:
    """Return the lines, and why the other items have none."""
    lines: dict[int, Line] = {}
    problems = {}
    taken: Counter[str] = Counter()  # two items can need the same product
    for item_id, wish in wishes.items():
        left = [
            replace(product, available=product.available - taken[product.product_id])
            for product in products[wish.name]
        ]
        if line := choose(left, wish):
            taken[line.product.product_id] += line.packs
            lines[item_id] = line
        else:
            problems[item_id] = find_problem(left, wish)
    return lines, problems


async def _find_extra(
    shop: Shop,
    chat_model: BaseChatModel | None,
    lines: dict[int, Line],
    fees: int,
    regular_items: list[Wish],
) -> ExtraItem | None:
    """Return the cheapest regular item that costs no more than twice the fee it saves."""
    products = await _search(shop, chat_model, regular_items)
    in_cart = {line.product.product_id for line in lines.values()}
    candidates = []
    for wish in regular_items:
        # The cheapest pack is enough here. Preferred brands still come first.
        by_price = sorted(products[wish.name], key=lambda product: product.price_paise)
        line = choose([p for p in by_price if p.product_id not in in_cart], wish)
        if line and line.price_paise <= 2 * fees:
            candidates.append((line.price_paise, wish, line))
    candidates.sort(key=lambda candidate: candidate[0])
    for item_price, wish, line in candidates[:MAX_EXTRA_TRIES]:
        price = await shop.price_cart([*lines.values(), line])
        if price.fees_paise is None:
            return None
        saved = fees - price.fees_paise
        if saved > 0 and item_price - saved <= saved:
            return ExtraItem(wish, line, saved, price)
    return None
