"""Collects what Saarthi may say about a flat when somebody asks: names, the list, orders, money.

Everything here is something that the group can already see. There are no logins, links, phone
numbers or full addresses, so the model that reads it cannot tell them to anybody.
"""

from dataclasses import dataclass, field
from zoneinfo import ZoneInfo

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi import clock
from saarthi.bot.buyer import describe_buyer
from saarthi.bot.drafts import Draft, Line, Section, write_drafts
from saarthi.bot.list_message import describe_question
from saarthi.bot.lists import EMPTY_STOCK, describe_staple, describe_stock
from saarthi.bot.settling import describe_money
from saarthi.bot.split_message import MAX_NAME_LENGTH, describe_shares
from saarthi.bot.telegram_tools import that_fit
from saarthi.buyers import is_expired
from saarthi.db.buyer_repository import BuyerRepository
from saarthi.db.cart_repository import CartRepository
from saarthi.db.models import (
    Cart,
    CartItem,
    CartStage,
    Cook,
    Household,
    Order,
    OrderStage,
    Ownership,
    ShopAccount,
)
from saarthi.db.order_repository import OrderRepository
from saarthi.db.repository import HouseholdRepository
from saarthi.domain.amounts import describe_amount
from saarthi.grocery_list import GroceryList, Person, is_ready
from saarthi.money import format_rupees
from saarthi.permissions import Role
from saarthi.shops import Shop

MAX_SECTION_LENGTH = 1500  # so that the facts of a large flat stay readable for the model
RUPEE = "₹"
AMOUNTS_FROM_CODE = (
    "I am not sure about the amounts in my answer, so here is exactly what I have saved."
)

HOW_TO = Section(
    Line("What people can do. Saarthi cannot do these things for them in an answer:"),
    [
        Line(f"- {line}")
        for line in (
            'Add an item: write or say it, for example "add 2 packets coffee" or "shampoo for me".',
            'Remove an item: write "remove the milk". The cook can only remove their own requests.',
            'Say who an item is for: write "the bread is mine", or tap Not mine under the list.',
            "Order: only the buyer can tap Place order or Cancel under the cart, and then pays the "
            "shop.",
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
            "/cook adds the cook. The admin sends it as a reply to the cook's message.",
        )
    ],
)
CANNOT = Section(
    Line("What Saarthi cannot do at all:"),
    [
        Line("- Compare two shops, move money, set reminders, call people or look at photos."),
        Line("- Say what a full address, a phone number or a login is. It does not know them."),
        Line("- Remember earlier questions. Every message must say what it is about."),
    ],
)
ORDER_STATES = {
    OrderStage.PAYMENT_PENDING: "waits for the buyer's payment",
    OrderStage.NEEDS_CHECKING: "the shop gave no clear answer, so Saarthi keeps asking it",
    OrderStage.PAYMENT_FAILED: "was not paid, so the buyer can tap Try again or Stop",
}


@dataclass
class Facts:
    sections: list[Section]
    money: list[Section]  # those of the sections that /balance shows too
    # Names that people or shops wrote. Only code may write an amount of money.
    names: set[str] = field(default_factory=set)

    @property
    def text(self) -> str:
        text = "\n\n".join(section.plain for section in self.sections)
        for name in self.names:
            if RUPEE in name:
                for shown in (name, name[:MAX_NAME_LENGTH]):  # a split makes long names shorter
                    text = text.replace(shown, shown.replace(RUPEE, ""))
        return text

    def write_amounts(self) -> list[Draft]:
        """Return messages with everything about money, for when the model got an amount wrong."""
        about_money = [one for one in self.sections if one in self.money or RUPEE in one.plain]
        return write_drafts([Section(Line(AMOUNTS_FROM_CODE)), *about_money])


async def collect_facts(
    session: AsyncSession, household: Household, asker: Person, shop: Shop
) -> Facts:
    repo = HouseholdRepository(session)
    grocery_list = await GroceryList.load(session, household, asker)
    items = [*grocery_list.items, *grocery_list.shown_extra_items]
    staples = await repo.list_staples(household.id)
    stock = await describe_stock(repo, household)
    money = [_shorten(section) for section in await describe_money(session, household)]
    sections = [
        await _describe_people(repo, household, asker),
        _describe_shop(shop),
        Section(Line("The buyer:"), _lines(await describe_buyer(session, household, shop))),
        await _describe_accounts(session, household, shop),
        _describe_list(grocery_list.cart, items),
        *await _describe_open_orders(session, household),
        *await _describe_waiting_splits(session, household),
        *money,
        *(Section(Line(f"In stock. {title}"), _lines(lines)) for title, lines in stock.items()),
        *([] if stock else [Section(Line(EMPTY_STOCK))]),
        Section(Line("Regular items:"), _lines([describe_staple(one) for one in staples])),
    ]
    names = await _list_names(repo, household, items)
    return Facts([*map(_shorten, sections), HOW_TO, CANNOT], money, names)


def _lines(texts: list[str]) -> list[Line]:
    return [Line(text) for text in texts]


def _shorten(section: Section) -> Section:
    shown = that_fit([line.plain for line in section.lines], MAX_SECTION_LENGTH)
    if hidden := len(section.lines) - len(shown):
        more = Line(f"- and {hidden} more that are left out here")
        return Section(section.heading, [*section.lines[: len(shown)], more])
    return section


async def _list_names(
    repo: HouseholdRepository, household: Household, items: list[CartItem]
) -> set[str]:
    people = await repo.list_everyone(household.id)
    stock = [item for item, _ in await repo.list_stock(household.id)]
    names = {person.name for person in people}
    names |= {name for item in items for name in (item.name, item.product_name, item.pack_size)}
    names |= {name for item in stock for name in (item.name, item.pack_size, item.ordered_by)}
    for staple in await repo.list_staples(household.id):
        names |= {staple.name, staple.preferred_brand}
    return {name for name in names if name}


async def _describe_people(
    repo: HouseholdRepository, household: Household, asker: Person
) -> Section:
    now = clock.now().astimezone(ZoneInfo(household.timezone))
    role = "the cook" if isinstance(asker, Cook) else "a flatmate"
    if not isinstance(asker, Cook) and asker.role == Role.ADMIN:
        role = "a flatmate and the Saarthi admin"
    flatmates = [
        f"{one.name} (admin)" if one.role == Role.ADMIN else one.name
        for one in await repo.list_flatmates(household.id)
    ]
    cooks = [cook.name for cook in await repo.list_cooks(household.id)]
    return Section(
        Line(f"Now it is {now:%A, %d %B %Y, %H:%M}."),
        [
            Line(f"The sender is {asker.name}, {role}."),
            Line(f"Flatmates: {', '.join(flatmates) or 'nobody has joined'}."),
            Line(f"Cook: {', '.join(cooks) or 'nobody'}."),
        ],
    )


def _describe_shop(shop: Shop) -> Section:
    can_order = "Saarthi can order there." if shop.can_order else "Saarthi cannot order there yet."
    lines = [Line(can_order)] + ([Line(f"{shop.warning}.")] if shop.warning else [])
    return Section(Line(f"The shop is {shop.name}."), lines)


async def _describe_accounts(session: AsyncSession, household: Household, shop: Shop) -> Section:
    buyers = BuyerRepository(session)
    lines = []
    for member in await HouseholdRepository(session).list_flatmates(household.id):
        if account := await buyers.find_account(member.id, shop.key):
            lines.append(Line(f"- {member.name}: {_describe_account(account)}"))
    title = f"Connected {shop.name} accounts. Orders go to the address in the buyer's account:"
    return Section(Line(title), lines or [Line("- none")])


def _describe_account(account: ShopAccount) -> str:
    if is_expired(account):
        return "the login does not work any more, so they must send /connect"
    if account.flat_address_id is None:
        return "no address is chosen yet, so they must send /connect"
    if account.flat_address_label is None:
        return "an address is chosen, but Saarthi does not know a short name for it"
    return f"the chosen address is {account.flat_address_label}"


def _describe_list(cart: Cart | None, items: list[CartItem]) -> Section:
    if not items:
        return Section(Line("The open grocery list is empty."))
    lines = [Line(f"- {_describe_item(item)}") for item in items]
    return Section(Line(f"The open grocery list. {_describe_total(cart)}"), lines)


def _describe_total(cart: Cart) -> str:
    if cart.stage != CartStage.OPEN:
        return "It has no prices yet."
    buyer = f"Its buyer is {cart.buyer.name}."
    if cart.total_paise is None:
        return f"The items cost {format_rupees(cart.items_paise)}, and fees are not known. {buyer}"
    total, fees = format_rupees(cart.total_paise), format_rupees(cart.fees_paise)
    discount = f" and a discount of {format_rupees(cart.discount_paise)}"
    with_discount = discount if cart.discount_paise else ""
    return f"The total is {total}, with {fees} of fees{with_discount}. {buyer}"


def _describe_item(item: CartItem) -> str:
    whose = {Ownership.COMMON: "for the whole flat", Ownership.UNKNOWN: "not decided for whom"}
    who = f"for {item.owner.name}" if item.owner else whose[item.ownership]
    asked_by = (item.request.cook or item.request.member).name
    asked = "added by Saarthi to avoid a fee" if item.is_fee_filler else f"asked for by {asked_by}"
    text = f"{item.name}{describe_amount(item.quantity, item.unit)}: {who}, {asked}"
    if item.packs:
        price = format_rupees(item.price_paise)
        text += f", {item.packs} x {item.product_name} ({item.pack_size}), {price}"
    return text if is_ready(item) else f"{text}, waits for an answer from {describe_question(item)}"


async def _describe_open_orders(session: AsyncSession, household: Household) -> list[Section]:
    """Describe the orders that the shop has not confirmed. Payment links are not for the model."""
    orders = OrderRepository(session)
    lines = []
    for cart in await CartRepository(session).list_unfinished(household.id):
        tries = await orders.list_for_cart(cart.id) if cart.stage == CartStage.ORDERING else []
        if tries and tries[-1].stage in ORDER_STATES:
            items = await orders.list_items(tries[-1].id)
            names = [item.name.replace(RUPEE, "") for item in items]
            lines.append(
                Line(
                    f"- {_name_order(tries[-1])}: {ORDER_STATES[tries[-1].stage]}. Items: "
                    f"{', '.join(names)}"
                )
            )
    return [Section(Line("Orders that are not placed yet:"), lines)] if lines else []


async def _describe_waiting_splits(session: AsyncSession, household: Household) -> list[Section]:
    lines = [
        Line(f"- {_name_order(order)}: {await describe_shares(session, order)}")
        for order in await OrderRepository(session).list_waiting(household.id)
    ]
    title = "Splits that no flatmate has approved yet. Until then, the next order is not possible:"
    return [Section(Line(title), lines)] if lines else []


def _name_order(order: Order) -> str:
    return f"the order of {order.buyer.name} for {format_rupees(order.total_paise)}"
