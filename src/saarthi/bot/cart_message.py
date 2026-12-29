"""Writes the priced cart, and the ordered cart. Everything that the total contains is shown."""

from saarthi.bot.buttons import (
    CONFIRM,
    FINAL_LABELS,
    PLACE,
    cart_buttons,
    empty_cart_button,
    not_mine_button,
    remove_extra_button,
    try_again_button,
)
from saarthi.bot.drafts import Draft, Line, Link, Section, write_drafts
from saarthi.bot.list_message import describe_purchase, describe_question, is_or_was
from saarthi.bot.telegram_tools import that_fit
from saarthi.db.models import (
    Cart,
    CartItem,
    Member,
    Order,
    OrderItem,
    Ownership,
    RecentCheck,
)
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import is_ready, waits_for_recent_answer
from saarthi.money import format_rupees
from saarthi.permissions import Role
from saarthi.pricing.choosing import MAX_PACKS, Problem
from saarthi.pricing.reprice import CartView
from saarthi.shops import Shop, find_product_link

TEST_MODE = "Test mode: this is a real {shop} cart, but ordering is switched off."
QUESTION = "Does anyone want to add something? If not, the buyer can tap {button} now."
NOT_INCLUDED = "Not part of this order yet: {names}."
NOTHING_READY = "Nothing on this list can be ordered yet."
# What people can do about items that are not ready, or that the shop does not have.
SAY_WHOSE = "Please say if {names} {are} common or personal."
SAY_IF_NEEDED = "Please check if {names} {are} still needed."
WHAT_HELPS = {
    Problem.NOT_FOUND: "I could not find {names}, please ask for {it} with another name.",
    Problem.NOT_ENOUGH_STOCK: "The shop does not have enough {names}, please ask for less.",
    Problem.TOO_LARGE: "The amount of {names} is too large, please ask for less.",
}
FEES_UNKNOWN = "{shop} did not tell its fees, so this cart cannot be ordered now."
AFTER_PROBLEM = "When there is a total, the buyer can tap {button}."
MAX_NAMES_LENGTH = 300  # for each sentence with names of items
# If the cart needs more than one message, product names are first made shorter.
PRODUCT_NAME_LENGTHS = (50, 25, 12)


def write_cart(view: CartView, shop: Shop) -> list[Draft]:
    """Return one message, or more if everything does not fit in one."""
    tries = [write_drafts(_sections(view, shop, length)) for length in PRODUCT_NAME_LENGTHS]
    drafts = next((drafts for drafts in tries if len(drafts) == 1), tries[0])
    # At the end, so that the buttons are always under the last message.
    is_complete = bool(_found(view)) and _has_total(view)
    drafts[-1].buttons += cart_buttons(view.cart, _final_button(shop) if is_complete else None)
    return drafts


def write_ordered_cart(
    order: Order, items: list[OrderItem], shop: str, request: str
) -> list[Draft]:
    """Return everything that was ordered, and last what its buyer is asked to do.

    The request is one line, so that it stays in one piece: only the last message has the payment
    link and tags the buyer. Product names are complete, because the buyer pays for these products.
    """
    chosen = [item for item in items if not item.is_fee_filler]
    groups = [("Common", [item for item in chosen if item.owner is None])]
    for owner in {item.owner.id: item.owner for item in chosen if item.owner}.values():
        own = [item for item in chosen if item.owner_member_id == owner.id]
        groups.append((f"Personal, {owner.name}", own))
    groups.append(("Extra item", [item for item in items if item.is_fee_filler]))

    sections = [Section(Line(f"Your {shop} cart: {format_rupees(order.total_paise)}"))]
    for heading, group in groups:
        if group:
            lines = [_ordered_line(item, order.shop) for item in group]
            sections.append(Section(Line(f"{heading}: {_price_of(group)}"), lines))
    sections.append(_fees(order))
    sections.append(Section(Line("", order.buyer, f", {request}")))
    return write_drafts(sections)


def _ordered_line(item: OrderItem, shop_key: str) -> Line:
    before, after = _around_product(item)
    if url := find_product_link(shop_key, item.product_id):
        return Line(before, text_after=after, link=Link(item.product_name, url))
    return Line(before + item.product_name + after)


def _final_button(shop: Shop) -> str:
    return PLACE if shop.can_order else CONFIRM


def _found(view: CartView) -> list[CartItem]:
    return [item for item in view.items if is_ready(item) and item.packs]


def _has_total(view: CartView) -> bool:
    return view.cart.total_paise is not None and not _has_price_problem(view)


def _sections(view: CartView, shop: Shop, name_length: int) -> list[Section]:
    ready = [item for item in view.items if is_ready(item)]
    found = _found(view)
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
    elif found and not _has_total(view):
        line = Line(FEES_UNKNOWN.format(shop=shop.name), button=try_again_button())
        sections.append(Section(line))
    sections += _other_items(view, ready, found)
    if not shop.can_order:
        sections.append(Section(Line(TEST_MODE.format(shop=shop.name))))
    return [*sections, _ending(view, shop)]


def _ending(view: CartView, shop: Shop) -> Section:
    """Say what happens next: who can finish the list, or what must be answered or changed first."""
    button = FINAL_LABELS[_final_button(shop)]
    left_out = [item for item in view.items if not is_ready(item) or not item.packs]
    if not _found(view):
        lines = [NOTHING_READY, *_what_helps(view, left_out)]
    elif not _has_total(view):
        lines = [AFTER_PROBLEM.format(button=button)]
    else:
        names = _join_names(left_out)
        lines = [NOT_INCLUDED.format(names=names)] if left_out else []
        lines.append(QUESTION.format(button=button))
    whose = "This week's buyer" if view.is_this_weeks_buyer else "The buyer of this cart"
    lines[-1] += f" {whose}: {view.cart.buyer.name}"
    return Section(Line(lines[0]), [Line(line) for line in lines[1:]])


def _what_helps(view: CartView, items: list[CartItem]) -> list[str]:
    """Return a sentence for each reason why items cannot be ordered yet."""
    waiting = [item for item in items if not is_ready(item)]
    by_sentence = {
        SAY_IF_NEEDED: [item for item in waiting if waits_for_recent_answer(item)],
        SAY_WHOSE: [item for item in waiting if not waits_for_recent_answer(item)],
    }
    for problem, sentence in WHAT_HELPS.items():
        by_sentence[sentence] = [i for i in items if view.problems.get(i.id) == problem]
    return [
        sentence.format(
            names=_join_names(affected),
            are="is" if len({item.name for item in affected}) == 1 else "are",
            it="it" if len({item.name for item in affected}) == 1 else "them",
        )
        for sentence, affected in by_sentence.items()
        if affected
    ]


def _join_names(items: list[CartItem]) -> str:
    """Return names such as "milk, eggs and bread", or "milk, eggs and 12 more"."""
    names = list(dict.fromkeys(item.name for item in items))
    shown = that_fit(names, MAX_NAMES_LENGTH)
    if hidden := len(names) - len(shown):
        shown.append(f"{hidden} more")
    return " and ".join([", ".join(shown[:-1]), shown[-1]] if len(shown) > 1 else shown)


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


def _price_of(items: list[CartItem] | list[OrderItem]) -> str:
    return format_rupees(sum(item.price_paise for item in items))


def _describe(item: CartItem, name_length: int) -> str:
    """Return what the shop would send, such as "- eggs: 2 x White Eggs, 6 pcs – ₹110"."""
    product = item.product_name
    if len(product) > name_length:
        product = f"{product[:name_length].strip()}…"
    before, after = _around_product(item)
    return before + product + after


def _around_product(item: CartItem | OrderItem) -> tuple[str, str]:
    """Return what is written before and after the name of the product."""
    size = f", {item.pack_size}" if item.pack_size else ""
    return f"- {item.name}: {item.packs} x ", f"{size} – {format_rupees(item.price_paise)}"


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


def _fees(cart: Cart | Order) -> Section:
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
