"""Writes the priced cart. Everything that the total contains is shown."""

from saarthi.bot.buttons import (
    cart_buttons,
    empty_cart_button,
    not_mine_button,
    remove_extra_button,
    try_again_button,
)
from saarthi.bot.drafts import Draft, Line, Section, write_drafts
from saarthi.bot.list_message import describe_purchase, describe_question, is_or_was
from saarthi.db.models import Cart, CartItem, Member, Ownership, RecentCheck
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import is_ready
from saarthi.money import format_rupees
from saarthi.permissions import Role
from saarthi.pricing.choosing import MAX_PACKS, Problem
from saarthi.pricing.reprice import CartView
from saarthi.shops import Shop

TEST_MODE = "Test mode: this is a real {shop} cart, but ordering is switched off."
QUESTION = "Does anyone want to add something?"
# If the cart needs more than one message, product names are first made shorter.
PRODUCT_NAME_LENGTHS = (50, 25, 12)


def write_cart(view: CartView, shop: Shop) -> list[Draft]:
    """Return one message, or more if everything does not fit in one."""
    tries = [write_drafts(_sections(view, shop, length)) for length in PRODUCT_NAME_LENGTHS]
    drafts = next((drafts for drafts in tries if len(drafts) == 1), tries[0])
    # At the end, so that the buttons are always under the last message.
    has_products = any(item.packs for item in view.items)
    can_order = shop.can_order and has_products and not _has_price_problem(view)
    drafts[-1].buttons += cart_buttons(view.cart, can_order)
    return drafts


def _sections(view: CartView, shop: Shop, name_length: int) -> list[Section]:
    ready = [item for item in view.items if is_ready(item)]
    found = [item for item in ready if item.packs]
    sections = [_title(view, shop, bool(found))]

    common = [item for item in found if item.ownership == Ownership.COMMON]
    if common:
        lines = [Line(_describe(item, name_length)) for item in common]
        sections.append(Section(Line(f"Common: {_price_of(common)}"), lines))
    owners: dict[int, Member] = {item.owner.id: item.owner for item in found if item.owner}
    for owner in owners.values():
        items = [item for item in found if item.owner_member_id == owner.id]
        heading = Line("Personal, ", owner, f": {_price_of(items)}")
        lines = [Line(_describe(i, name_length), button=not_mine_button(i)) for i in items]
        sections.append(Section(heading, lines))
    if view.extra:
        line = Line(_describe(view.extra, name_length), button=remove_extra_button(view.extra))
        sections.append(Section(Line("Extra item:"), [line, Line(_reason(view))]))
    if found:
        sections.append(_fees(view.cart))
    if _has_price_problem(view):
        sections.append(Section(_price_problem(view, shop)))
    sections += _other_items(view, ready, found)
    if not shop.can_order:
        sections.append(Section(Line(TEST_MODE.format(shop=shop.name))))
    return [*sections, Section(Line(_ending(view)))]


def _ending(view: CartView) -> str:
    whose = "This week's buyer" if view.is_this_weeks_buyer else "The buyer of this cart"
    return f"{QUESTION} {whose}: {view.cart.buyer.name}"


def _title(view: CartView, shop: Shop, has_products: bool) -> Section:
    cart = view.cart
    total = "nothing found"
    if has_products and cart.total_paise is None:
        total = f"{format_rupees(cart.items_paise)} + fees"
    elif has_products:
        total = format_rupees(cart.total_paise)
    lines = [Line(f"({shop.warning})")] if shop.warning else []
    if note := _comparison_note(view, shop):
        lines.append(Line(note))
    return Section(Line(f"{shop.name} cart: {total}"), lines)


def _comparison_note(view: CartView, shop: Shop) -> str:
    """Return one concise line for Swiggy fallback or cross-shop price comparison."""
    comparison = view.comparison
    if comparison is None:
        return ""
    if comparison.unavailable:
        return f"{comparison.shop_name} didn't respond, so I've prepared the cart with {shop.name}."
    offer = comparison.offer
    if offer is None or comparison.found_count == 0:
        return f"Compared with {comparison.shop_name}: none of these items found."
    coverage = (
        f" ({comparison.found_count}/{comparison.requested_count} items)"
        if comparison.found_count < comparison.requested_count
        else ""
    )
    other_total = offer.price.total_paise
    if other_total is None:
        return (
            f"Compared with {comparison.shop_name}: "
            f"{format_rupees(offer.price.items_paise)} + fees{coverage}."
        )
    primary_total = view.cart.total_paise
    if primary_total is None or coverage:
        return f"Compared with {comparison.shop_name}: {format_rupees(other_total)}{coverage}."
    if other_total > primary_total:
        savings = format_rupees(other_total - primary_total)
        return (
            f"Compared with {comparison.shop_name}: "
            f"{format_rupees(other_total)} ({shop.name} saves {savings})."
        )
    if other_total < primary_total:
        diff = format_rupees(primary_total - other_total)
        return (
            f"Compared with {comparison.shop_name}: "
            f"{format_rupees(other_total)} ({comparison.shop_name} is {diff} cheaper)."
        )
    return f"Compared with {comparison.shop_name}: {format_rupees(other_total)} (same total)."


def _price_of(items: list[CartItem]) -> str:
    return format_rupees(sum(item.price_paise for item in items))


def _describe(item: CartItem, name_length: int) -> str:
    """Return what the shop would send, such as "- eggs: 2 x White Eggs, 6 pcs – ₹110"."""
    product = item.product_name
    if len(product) > name_length:
        product = f"{product[:name_length].strip()}…"
    size = f", {item.pack_size}" if item.pack_size else ""
    return f"- {item.name}: {item.packs} x {product}{size} – {format_rupees(item.price_paise)}"


def _reason(view: CartView) -> str:
    """Explain why the extra item is there: "Adding ₹55 dishwash gel removes the ₹35 fee, ..."."""
    price, saved = view.extra.price_paise, view.cart.saved_fees_paise
    effect = f"lowers the fees by {format_rupees(saved)}"
    if view.cart.fees_paise == 0:
        effect = f"removes the {format_rupees(saved)} fee"
    if price > saved:
        result = f"it really costs {format_rupees(price - saved)}"
    elif price == saved:
        result = "it really costs nothing"
    else:
        result = f"you pay {format_rupees(saved - price)} less"
    return f"Adding {format_rupees(price)} {view.extra.name} {effect}, so {result}."


def _fees(cart: Cart) -> Section:
    fees = "not known yet"
    if cart.fees_paise is not None:
        fees = format_rupees(cart.fees_paise) if cart.fees_paise else "none"
    discount = [Line(f"Discount: {format_rupees(cart.discount_paise)}")]
    return Section(Line(f"Fees: {fees}"), discount if cart.discount_paise else [])


def _has_price_problem(view: CartView) -> bool:
    return bool(view.price_problem or view.items_in_the_way)


def _price_problem(view: CartView, shop: Shop) -> Line:
    """Say why there is no total, with a button that helps."""
    if not view.items_in_the_way:
        text = f"{view.price_problem} So this cart cannot be ordered now."
        return Line(text, button=try_again_button())
    count = view.items_in_the_way
    text = (
        f", {count} {'item is' if count == 1 else 'items are'} already in the cart that "
        f"{shop.name} keeps for programs like me. You cannot see that cart in the {shop.name} "
        "app. I changed nothing, so I cannot see the fees, and this list cannot be ordered now. "
        f"If nobody needs what is in it, please tap Empty the {shop.name} cart."
    )
    return Line("", view.cart.buyer, text, empty_cart_button(view.cart, shop.name))


def _other_items(view: CartView, ready: list[CartItem], found: list[CartItem]) -> list[Section]:
    missing = [item for item in ready if not item.packs]
    by_problem = {p: [i for i in missing if view.problems[i.id] == p] for p in Problem}
    parts = {
        "Not found:": [i.name for i in by_problem[Problem.NOT_FOUND]],
        "Not enough in stock:": [i.name for i in by_problem[Problem.NOT_ENOUGH_STOCK]],
        f"Amount is too large (more than {MAX_PACKS} packs):": [
            i.name + describe_amount(i.quantity, i.unit) for i in by_problem[Problem.TOO_LARGE]
        ],
        "Waiting for an answer:": [
            f"{item.name} ({describe_question(item)})" for item in view.items if not is_ready(item)
        ],
        "Checked:": [_checked(i) for i in found if i.recent_check == RecentCheck.NEEDED],
    }
    return [
        Section(Line(heading), [Line(f"- {text}") for text in texts])
        for heading, texts in parts.items()
        if texts
    ]


def _checked(item: CartItem) -> str:
    request = item.request
    who = "the cook" if request.source == Role.COOK else request.member.name
    purchase = f"{is_or_was(item)} {describe_purchase(item)}"
    return f"{item.name} {purchase}, but {who} checked and it is needed"
