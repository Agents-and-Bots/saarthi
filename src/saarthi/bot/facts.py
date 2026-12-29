"""Collects what Saarthi may say about a flat when somebody asks: names, the list, orders, money.

Everything here is something that the group can already see. There are no logins, links, phone
numbers or full addresses, so the model that reads it cannot tell them to anybody.

The cook gets other facts, which are built without any money and without the address. So the model
cannot tell the cook what it does not know.
"""

from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.agent.prompt import quote_name
from saarthi.bot.buyer import describe_buyer
from saarthi.bot.drafts import Draft, Line, Section, write_drafts
from saarthi.bot.list_message import describe_question
from saarthi.bot.lists import EMPTY_STOCK, describe_staple, describe_stock
from saarthi.bot.settling import RECENT_ORDERS, describe_money
from saarthi.bot.split_message import describe_shares
from saarthi.bot.telegram_tools import WriteName, that_fit
from saarthi.buyers import is_expired
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.cart_repository import CartRepository
from saarthi.db.models import (
    Cart,
    CartItem,
    CartStage,
    Cook,
    Household,
    Member,
    Order,
    OrderItem,
    OrderStage,
    Ownership,
    ShopAccount,
)
from saarthi.db.money_repository import MoneyRepository
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import GroceryList, Person, is_ready
from saarthi.money import format_rupees
from saarthi.permissions import Role
from saarthi.settling import suggest_payments
from saarthi.shops import Shop

MAX_SECTION_LENGTH = 1500  # so that the facts of a large flat stay readable for the model
MAX_LENGTH_OF_NAMES = 120
RUPEE = "₹"
AMOUNTS_FROM_CODE = (
    "I am not sure about the amounts in my answer, so here is exactly what I have saved."
)

HOW_TO_ORDER = (
    "- Order: only the buyer can tap Place order or Cancel under the cart, and then pays the shop."
)
HOW_TO_CONFIRM = (
    "- Finish the open list: only the buyer can tap Confirm order under the cart, at any time. "
    "This closes the list, but nothing is ordered or paid, because ordering is switched off. The "
    "button is only there if the shop tells the total, and has an item that waits for no answer."
)
HOW_TO_CANCEL = "- Drop the open list: only the buyer can tap Cancel under the cart."
HOW_TO = Section(
    Line("What people can do. Saarthi cannot do these things for them in an answer:"),
    [
        Line(f"- {line}")
        for line in (
            'Add an item: write or say it, for example "add 2 packets coffee" or "shampoo for me".',
            'Remove an item: write "remove the milk".',
            'Say who an item is for: write "the bread is mine", or tap Not mine under the list.',
            "Change the buyer: any flatmate taps Change buyer under the cart or under /buyer.",
            "Approve or correct a split: any flatmate taps Approve or Change under it. /balance "
            "shows it again.",
            "Pay each other: outside Saarthi, for example by UPI. Then the payer taps I paid, and "
            "the receiver taps Received. /balance shows the buttons.",
            "Saarthi posts who pays whom every Sunday at 10:00. The buyer changes every Monday.",
            "/start sets up the flat and shows the Join button.",
            "/connect connects a flatmate's own shop account, or changes the flat's address in it.",
            "/disconnect deletes a flatmate's own login.",
            "/buyer shows this week's buyer and the next turns.",
            "/balance shows who owes what, the open payments and the newest orders.",
            "/stock shows what is at home or on the way.",
            "/staples shows the regular items. The admin can use /staples add <name> and /staples "
            "remove <name>.",
            "/brands Amul, Tata saves a flatmate's own preferred brands.",
            "/leave lets a flatmate leave the flat, after everything is approved and settled.",
            "/reset lets a flatmate start again: Saarthi forgets the conversation and closes the "
            "open list, and a list that nobody has paid. Orders, stock and money stay.",
            "/cook makes a link that works once and for 24 hours. Forward it to the cook. They "
            "open it, and then ask for groceries in a private chat with Saarthi. The admin adds "
            "the first cook. Any flatmate can suggest a new one, and then all must approve.",
        )
    ],
)
CANNOT = Section(
    Line("What Saarthi cannot do at all:"),
    [
        Line("- Move money, set reminders, call people or look at photos."),
        Line("- Say what a full address, a phone number or a login is. It does not know them."),
    ],
)
HOW_TO_FOR_COOK = Section(
    Line("What the cook can do in this private chat, with a text or a voice note:"),
    [
        Line("- Ask for an item, or say that it is finished. Saarthi tells the flatmates."),
        Line("- Remove an item that they asked for themselves, for example: remove the milk."),
        Line("- Answer if something that was bought recently was found or is still needed."),
        Line("- Ask what is on the list, what was ordered, and what is at home."),
        Line("- /stock shows what is at home or on the way. /start changes the language."),
        Line("- /reset makes Saarthi forget the conversation in this chat. The list stays."),
    ],
)
CANNOT_FOR_COOK = Section(
    Line("What Saarthi cannot do or say here:"),
    [
        Line("- Anything about prices, costs, money or the address. Flatmates can answer that."),
        Line("- Order. One of the flatmates orders and pays."),
        Line("- Set reminders, call people or look at photos."),
    ],
)
TEST_MODE = (
    "Test mode: ordering is switched off, so nobody can order with Saarthi now. It only fills a "
    "real {shop} cart and shows the real total. There is no button Place order. The buyer can tap "
    "Confirm order, which only closes the list."
)
STOP_ONLY = (
    "was not paid. The buyer can tap Stop, but not Try again, because ordering is switched off"
)
PAID_OTHERWISE = "was paid, but the shop shows another total, so Saarthi cannot split it"
ORDER_STATES = {
    OrderStage.PAYMENT_PENDING: "waits for the buyer's payment",
    OrderStage.NEEDS_CHECKING: "the shop gave no clear answer, so Saarthi keeps asking it",
    OrderStage.PAYMENT_FAILED: "was not paid, so the buyer can tap Try again or Stop",
}
PLACED_STATES = {
    OrderStage.PLACED: "on the way",
    OrderStage.DELIVERED: "delivered",
    OrderStage.CANCELLED: "cancelled by the shop later, so nobody got these items",
}


@dataclass
class Facts:
    text: str  # for the model
    money: list[Section] = field(default_factory=list)  # for people, empty for the cook

    def write_amounts(self) -> list[Draft]:
        """Return messages with everything about money, for when the model got an amount wrong."""
        return write_drafts([Section(Line(AMOUNTS_FROM_CODE)), *self.money])


def _write(name: str) -> str:
    """Write a name that people or a shop chose. Only code may write an amount of money."""
    return quote_name(name.replace(RUPEE, ""), MAX_LENGTH_OF_NAMES)


async def collect_facts(
    session: AsyncSession, household: Household, asker: Person, shop: Shop
) -> Facts:
    if isinstance(asker, Cook):
        return Facts(await _collect_for_cook(session, household, asker, shop))
    repo = HouseholdRepository(session)
    grocery_list = await GroceryList.load(session, household, asker)
    staples = await repo.list_staples(household.id)
    for_people = await _describe_all_money(session, household, grocery_list, shop, str)
    balances = await describe_money(session, household)  # these say it if nobody owes anything
    sections = [
        await _describe_people(repo, household, asker),
        _describe_shop(shop),
        Section(Line("The buyer:"), _lines(await describe_buyer(session, household, shop, _write))),
        await _describe_accounts(session, household, shop),
        *await _describe_all_money(session, household, grocery_list, shop, _write),
        *await _describe_goods(session, household),
        Section(Line("Regular items:"), _lines([describe_staple(one, _write) for one in staples])),
    ]
    buttons = [HOW_TO_ORDER] if shop.can_order else [HOW_TO_CONFIRM, HOW_TO_CANCEL]
    how_to = Section(HOW_TO.heading, [*_lines(buttons), *HOW_TO.lines])
    text = _join([*map(_shorten, sections), how_to, CANNOT])
    money = [one for one in for_people if one in balances or RUPEE in one.plain]
    return Facts(text, [_shorten(section) for section in money])


async def _describe_all_money(
    session: AsyncSession,
    household: Household,
    grocery_list: GroceryList,
    shop: Shop,
    write: WriteName,
) -> list[Section]:
    items = [*grocery_list.items, *grocery_list.shown_extra_items]
    return [
        _describe_list(grocery_list.cart, items, write),
        *await _describe_open_orders(session, household, shop, write),
        *await _describe_waiting_splits(session, household, write),
        *await describe_money(session, household, write),
        *await _describe_suggestion(session, household, write),
    ]


async def _describe_goods(
    session: AsyncSession, household: Household, *, common_only: bool = False
) -> list[Section]:
    """Describe the newest orders and the stock, without any money."""
    placed = await MoneyRepository(session).list_recent_orders(household.id, RECENT_ORDERS)
    orders = OrderRepository(session)
    stock = await describe_stock(
        HouseholdRepository(session), household, _write, common_only=common_only
    )
    order_sections = []
    for one in placed:
        order_items = await orders.list_items(one.id)
        if common_only:
            order_items = [item for item in order_items if item.owner_member_id is None]
            if not order_items:
                continue
        order_sections.append(_describe_placed(one, order_items, household))
    return [
        *order_sections,
        *(Section(Line(f"In stock. {title}"), _lines(lines)) for title, lines in stock.items()),
        *([] if stock else [Section(Line(EMPTY_STOCK))]),
    ]


async def _collect_for_cook(
    session: AsyncSession, household: Household, cook: Cook, shop: Shop
) -> str:
    """Collect only what the cook may know: names and common items, no personal items or money."""
    repo = HouseholdRepository(session)
    items = [
        item
        for item in (await GroceryList.load(session, household, cook)).items
        if item.owner_member_id is None and item.ownership != Ownership.PERSONAL
    ]
    staples = [f"- {_write(staple.name)}" for staple in await repo.list_staples(household.id)]
    being_ordered = _lines(await _list_being_ordered(session, household, common_only=True))
    title = "The open list. These items are NOT ordered yet:" if items else "The list is empty."
    ordering = Section(Line("Being ordered right now, but NOT sure yet:"), being_ordered)
    sections = [
        await _describe_people(repo, household, cook),
        Section(Line((await describe_buyer(session, household, shop, _write))[0])),
        Section(Line(title), _lines([f"- {_describe_wish(item, _write)}" for item in items])),
        *([ordering] if being_ordered else []),
        *await _describe_goods(session, household, common_only=True),
        Section(Line("Regular items:"), _lines(staples)),
    ]
    return _join([*map(_shorten, sections), HOW_TO_FOR_COOK, CANNOT_FOR_COOK])


async def _list_being_ordered(
    session: AsyncSession, household: Household, *, common_only: bool = False
) -> list[str]:
    orders, lines = OrderRepository(session), []
    for order in await _find_open_orders(session, household):
        lines += [
            f"- {_write(item.name)}"
            for item in await orders.list_items(order.id)
            if not common_only or item.owner_member_id is None
        ]
    return list(dict.fromkeys(lines))


async def _find_open_orders(session: AsyncSession, household: Household) -> list[Order]:
    """Return the newest try of each cart that is being ordered, if its end can still come.

    An order that is not clear also counts if /reset has closed its list, because it may exist.
    """
    newest = [
        order
        for order in await OrderRepository(session).list_unpaid(household.id)
        if order.stage == OrderStage.NEEDS_CHECKING
        and (await session.get(Cart, order.cart_id)).stage == CartStage.CANCELLED
    ]
    for cart in await CartRepository(session).list_unfinished(household.id):
        if cart.stage == CartStage.ORDERING:
            newest += (await OrderRepository(session).list_for_cart(cart.id))[-1:]
    return [one for one in newest if one.is_watched or not one.is_paid_otherwise]


def _join(sections: list[Section]) -> str:
    return "\n\n".join(section.plain for section in sections)


def _lines(texts: list[str]) -> list[Line]:
    return [Line(text) for text in texts]


def _shorten(section: Section) -> Section:
    shown = that_fit([line.plain for line in section.lines], MAX_SECTION_LENGTH)
    if hidden := len(section.lines) - len(shown):
        more = Line(f"- and {hidden} more that are left out here")
        return Section(section.heading, [*section.lines[: len(shown)], more])
    return section


async def _describe_people(
    repo: HouseholdRepository, household: Household, asker: Person
) -> Section:
    now = clock.now().astimezone(ZoneInfo(household.timezone))
    role = "the cook" if isinstance(asker, Cook) else "a flatmate"
    if not isinstance(asker, Cook) and asker.role == Role.ADMIN:
        role = "a flatmate and the Saarthi admin"
    flatmates = [
        _write(one.name) + (" (admin)" if one.role == Role.ADMIN else "")
        for one in await repo.list_flatmates(household.id)
    ]
    cook = await repo.cooks.find_of_flat(household.id)
    return Section(
        Line(f"Now it is {now:%A, %d %B %Y, %H:%M}."),
        [
            Line(f"The sender is {_write(asker.name)}, {role}."),
            Line(f"Flatmates: {', '.join(flatmates) or 'nobody has joined'}."),
            Line(f"Cook: {_write(cook.name) if cook else 'nobody'}."),
        ],
    )


def _describe_shop(shop: Shop) -> Section:
    can_order = "Saarthi can order there." if shop.can_order else TEST_MODE.format(shop=shop.name)
    lines = [Line(can_order)] + ([Line(f"{shop.warning}.")] if shop.warning else [])
    if shop.can_order:
        how = "Only the buyer can order, with the button Place order. Then the buyer pays the shop."
        lines.append(Line(how))
    return Section(Line(f"The shop is {shop.name}."), lines)


async def _describe_accounts(session: AsyncSession, household: Household, shop: Shop) -> Section:
    buyers = BuyerRepository(session)
    lines = []
    for member in await HouseholdRepository(session).list_flatmates(household.id):
        if account := await buyers.find_account(member.id, shop.key):
            lines.append(Line(f"- {_write(member.name)}: {_describe_account(account)}"))
    title = f"Connected {shop.name} accounts. Orders go to the address in the buyer's account:"
    return Section(Line(title), lines or [Line("- none")])


def _describe_account(account: ShopAccount) -> str:
    if is_expired(account):
        return "the login does not work any more, so they must send /connect"
    if account.flat_address_id is None:
        return "no address is chosen yet, so they must send /connect"
    if account.flat_address_label is None:
        return "an address is chosen, but Saarthi does not know a short name for it"
    return f"the chosen address is {_write(account.flat_address_label)}"


def _describe_list(cart: Cart | None, items: list[CartItem], write: WriteName) -> Section:
    if not items:
        return Section(Line("The open grocery list is empty."))
    lines = [Line(f"- {_describe_item(item, write)}") for item in items]
    title = "The open list. These items are NOT ordered yet, and nobody has paid for them."
    return Section(Line(f"{title} {_describe_total(cart, write)}"), lines)


def _describe_total(cart: Cart, write: WriteName) -> str:
    if cart.stage != CartStage.OPEN:
        return "It has no prices yet."
    buyer = f"Its buyer is {write(cart.buyer.name)}."
    if cart.total_paise is None:
        return f"The items cost {format_rupees(cart.items_paise)}, and fees are not known. {buyer}"
    total, fees = format_rupees(cart.total_paise), format_rupees(cart.fees_paise)
    discount = f" and a discount of {format_rupees(cart.discount_paise)}"
    with_discount = discount if cart.discount_paise else ""
    return f"The total is {total}, with {fees} of fees{with_discount}. {buyer}"


def _describe_item(item: CartItem, write: WriteName) -> str:
    text = _describe_wish(item, write)
    if item.packs:
        price = format_rupees(item.price_paise)
        product = f"{write(item.product_name)} ({write(item.pack_size)})"
        text += f", {item.packs} x {product}, {price}"
    return text


def _describe_wish(item: CartItem, write: WriteName) -> str:
    whose = {Ownership.COMMON: "for the whole flat", Ownership.UNKNOWN: "not decided for whom"}
    who = f"for {write(item.owner.name)}" if item.owner else whose[item.ownership]
    asked_by = write((item.request.cook or item.request.member).name)
    asked = "added by Saarthi to avoid a fee" if item.is_fee_filler else f"asked for by {asked_by}"
    text = f"{write(item.name)}{describe_amount(item.quantity, item.unit)}: {who}, {asked}"
    if is_ready(item):
        return text
    return f"{text}, waits for an answer from {describe_question(item, write)}"


async def _describe_open_orders(
    session: AsyncSession, household: Household, shop: Shop, write: WriteName
) -> list[Section]:
    """Describe the orders that the shop has not confirmed. Payment links are not for the model."""
    lines = []
    for order in await _find_open_orders(session, household):
        if order.stage in ORDER_STATES:
            items = await OrderRepository(session).list_items(order.id)
            names = ", ".join(write(item.name) for item in items)
            state = _describe_state(order, shop)
            lines.append(Line(f"- {_name_order(order, write)}: {state}. Items: {names}"))
    return (
        [
            Section(
                Line(
                    "Orders that still wait for the payment or the shop. They are NOT placed yet:"
                ),
                lines,
            )
        ]
        if lines
        else []
    )


def _describe_state(order: Order, shop: Shop) -> str:
    if order.is_paid_otherwise:
        return PAID_OTHERWISE
    if order.stage == OrderStage.PAYMENT_FAILED and not shop.can_order:
        return STOP_ONLY
    return ORDER_STATES[order.stage]


async def _describe_waiting_splits(
    session: AsyncSession, household: Household, write: WriteName
) -> list[Section]:
    lines = [
        Line(f"- {_name_order(order, write)}: {await describe_shares(session, order, write)}")
        for order in await OrderRepository(session).list_waiting(household.id)
    ]
    title = "Splits that no flatmate has approved yet. Until then, the next order is not possible:"
    return [Section(Line(title), lines)] if lines else []


async def _describe_suggestion(
    session: AsyncSession, household: Household, write: WriteName
) -> list[Section]:
    """Say who would pay whom now, because the balances alone do not tell it."""
    people = await HouseholdRepository(session).list_everyone(household.id)
    names = {person.id: write(person.name) for person in people if isinstance(person, Member)}
    lines = [
        Line(
            f"- {names[one.payer_id]} would pay {names[one.receiver_id]} {format_rupees(one.paise)}"
        )
        for one in await suggest_payments(session, household.id)
    ]
    title = "Who would pay whom if the flat settled now, with everything that is still open:"
    return [Section(Line(title), lines)] if lines else []


def _describe_placed(order: Order, items: list[OrderItem], household: Household) -> Section:
    """Describe what was bought, without any money."""
    day = f"{order.placed_at.astimezone(ZoneInfo(household.timezone)):%d %b}"
    title = f"Already ordered on {day} by {_write(order.buyer.name)}, {PLACED_STATES[order.stage]}:"
    return Section(Line(title), [Line(f"- {_describe_ordered(item)}") for item in items])


def _describe_ordered(item: OrderItem) -> str:
    who = f"for {_write(item.owner.name)}" if item.owner else "for the whole flat"
    product = f"{_write(item.product_name)} ({_write(item.pack_size)})"
    return f"{_write(item.name)}: {who}, {item.packs} x {product}"


def _name_order(order: Order, write: WriteName) -> str:
    return f"the order of {write(order.buyer.name)} for {format_rupees(order.total_paise)}"
