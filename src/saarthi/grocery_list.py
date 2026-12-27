"""The rules of the open grocery list: who may answer what, and what happens to an item next.

Buttons and the agent's tools both use GroceryList, so they always follow the same rules. A method
raises Refused if the person may not do something. Nothing is saved until the caller commits.
"""

from dataclasses import dataclass, field
from decimal import Decimal
from enum import StrEnum

from sqlalchemy.ext.asyncio import AsyncSession

from saarthi.db.cart_repository import CartRepository
from saarthi.db.models import (
    Cart,
    CartItem,
    CartStage,
    Cook,
    Household,
    Member,
    Ownership,
    RecentCheck,
    Request,
)
from saarthi.domain.inventory import check_recent_inventory, names_match, normalize_item_name
from saarthi.domain.schemas import InventorySnapshot, RequestedItem
from saarthi.permissions import Action, Refused, Role, refusal

Person = Member | Cook

NOT_ON_LIST = "This item is not on the open list any more."
ALREADY_ANSWERED = "This question has already been answered."
ONLY_REQUESTER = "Sorry, only the person who asked for this item can answer."
NEWER_QUESTION = "There is a newer question about these items. Please answer that one."


class QuestionKind(StrEnum):
    RECENT = "recent"  # found it, or still needed?
    OWNER = "owner"  # common or personal?


@dataclass
class Question:
    kind: QuestionKind
    request: Request
    items: list[CartItem]
    person: Person | None  # who must answer, or None if any flatmate can
    number: int  # see Request.owner_question


@dataclass
class ListUpdate:
    """What the group should be told after a message or a button tap."""

    changed: bool
    items: list[CartItem]  # everything on the list now
    questions: list[Question]
    already_listed: list[str]


# --- Facts about one item ---


def is_on_list(item: CartItem) -> bool:
    return item.recent_check != RecentCheck.SKIPPED


def waits_for_recent_answer(item: CartItem) -> bool:
    return item.recent_check == RecentCheck.ASKED


def waits_for_owner(item: CartItem) -> bool:
    """Only asked once the item is clear or needed, so people get one question at a time."""
    is_wanted = item.recent_check in (RecentCheck.CLEAR, RecentCheck.NEEDED)
    return is_wanted and item.ownership == Ownership.UNKNOWN


def is_ready(item: CartItem) -> bool:
    return is_on_list(item) and not waits_for_recent_answer(item) and not waits_for_owner(item)


def who_answers_recent(request: Request) -> Person | None:
    """Return the person who asked, or None (any flatmate) if they are no longer a flatmate."""
    if request.cook:
        return request.cook
    return request.member if request.member.is_active else None


def who_answers_owner(request: Request) -> Person | None:
    """Return the flatmate who asked, or None (any flatmate) if the cook asked."""
    return None if request.source == Role.COOK else who_answers_recent(request)


def is_for(item: CartItem, ownership: Ownership, owner: Member | None) -> bool:
    return item.ownership == ownership and _has_stock_of(item, owner)


def _has_stock_of(item: CartItem, owner: Member | None) -> bool:
    """Check if an item is compared with this owner's own stock, or with the flat's for None."""
    return item.owner_member_id == (owner.id if owner else None)


def is_same_person(first: Person | None, second: Person | None) -> bool:
    return type(first) is type(second) and first is not None and first.id == second.id


# --- The list ---


@dataclass
class GroceryList:
    """One flat's open list, as used by one person."""

    carts: CartRepository
    household: Household
    person: Person
    cart: Cart | None
    all_items: list[CartItem]
    new_request: Request | None = None  # the message being read now, once it adds an item
    _changed: bool = False
    _touched: list[CartItem] = field(default_factory=list)  # may need a question now
    _already_listed: list[str] = field(default_factory=list)
    _answered: list[CartItem] = field(default_factory=list)  # found or needed, in this message

    @classmethod
    async def load(
        cls, session: AsyncSession, household: Household, person: Person
    ) -> "GroceryList":
        carts = CartRepository(session)
        cart = await carts.find_open_cart(household.id)
        items = await carts.list_items(cart) if cart else []
        return cls(carts, household, person, cart, items)

    @property
    def items(self) -> list[CartItem]:
        return [item for item in self.all_items if is_on_list(item)]

    def find_item(self, item_id: int) -> CartItem:
        """Find an item by the ID in a button. Only this flat's open list is searched."""
        for item in self.all_items:
            if item.id == item_id:
                return item
        raise Refused(NOT_ON_LIST)

    def find_named(self, name: str) -> list[CartItem]:
        """Return items with this name, or with a similar name if there is no exact match."""
        key = normalize_item_name(name)
        exact = [item for item in self.items if item.canonical_name == key]
        return exact or [item for item in self.items if names_match(item.name, name)]

    def is_own_request(self, item: CartItem) -> bool:
        return is_same_person(self.person, who_answers_recent(item.request))

    # --- Adding ---

    async def add(
        self,
        name: str,
        amount: tuple[Decimal, str] | None,
        ownership: Ownership,
        owner: Member | None,
        message_text: str,
    ) -> None:
        """Add an item, unless it is already on the list for the same purpose."""
        key = normalize_item_name(name)
        if any(
            item.canonical_name == key and _has_stock_of(item, owner) for item in self._answered
        ):
            return  # "found the oil" already says what to do with the oil
        for item in self.items:
            if item.canonical_name == key and self._is_repeat(item, ownership, owner):
                self._already_listed.append(item.name)
                if self.is_own_request(item):
                    self._touched.append(item)  # asks an open question again
                return

        quantity, unit = amount or (None, None)
        item = CartItem(
            request=await self._get_new_request(message_text),
            name=name,
            canonical_name=key,
            quantity=quantity,
            unit=unit,
            ownership=ownership,
            owner=owner,
        )
        await self._check_recent(item)
        self.carts.session.add(item)
        await self.carts.session.flush()
        self.all_items.append(item)
        self._mark_changed(item)

    def _is_repeat(self, item: CartItem, ownership: Ownership, owner: Member | None) -> bool:
        # Two people may each want their own, so an undecided item is only a repeat for its sender.
        is_other_persons = ownership == Ownership.UNKNOWN and not self.is_own_request(item)
        return is_for(item, ownership, owner) and not is_other_persons

    async def _get_new_request(self, message_text: str) -> Request:
        if self.new_request is None:
            if self.cart is None:
                self.cart = await self.carts.open_cart(self.household.id)
            is_cook = isinstance(self.person, Cook)
            self.new_request = Request(
                cart_id=self.cart.id,
                source=Role.COOK if is_cook else Role.FLATMATE,
                member=None if is_cook else self.person,
                cook=self.person if is_cook else None,
                message_text=message_text,
                owner_question=0,
            )
        return self.new_request

    async def _check_recent(self, item: CartItem) -> None:
        """Compare a personal item with its owner's own stock, and others with the flat's."""
        owner_id = item.owner.id if item.owner else None
        stock = await self.carts.list_stock_of(self.household.id, owner_id)
        purchases = [
            InventorySnapshot(
                canonical_name=bought.canonical_name,
                display_name=bought.name,
                quantity=bought.quantity,
                unit=bought.pack_size,
                last_purchased_at=bought.last_bought_at,
                estimated_days_supply=bought.expected_days,
            )
            for bought in stock
        ]
        hits = check_recent_inventory([RequestedItem(name=item.name)], purchases).duplicate_hits
        if not hits:
            item.recent_check = RecentCheck.CLEAR
            item.recent_purchase = item.bought_days_ago = None
            return
        [hit] = hits
        amount = f"{hit.quantity_bought:g} x {hit.unit}"
        item.recent_check = RecentCheck.ASKED
        item.recent_purchase = f"{hit.inventory_display_name} ({amount})"
        item.bought_days_ago = hit.days_since_purchase

    # --- Found it, or still needed? ---

    def can_answer_recent(self, item: CartItem) -> bool:
        return waits_for_recent_answer(item) and self._may_answer(who_answers_recent(item.request))

    async def answer_recent(self, item: CartItem, still_needed: bool) -> None:
        if not waits_for_recent_answer(item):
            raise Refused(ALREADY_ANSWERED)
        self._require_answer_from(who_answers_recent(item.request))
        item.recent_check = RecentCheck.NEEDED if still_needed else RecentCheck.SKIPPED
        self._answered.append(item)
        self._mark_changed(item)

    # --- Common or personal? ---

    def items_in_question(self, request_id: int, number: int) -> list[CartItem]:
        """Return the items a "common or personal?" button is about, if this person may answer."""
        items = [item for item in self.all_items if item.request_id == request_id]
        if not items:
            raise Refused(NOT_ON_LIST)
        request = items[0].request
        self._require_flatmate()
        self._require_answer_from(who_answers_owner(request))
        unclear = [item for item in items if waits_for_owner(item)]
        if not unclear:
            raise Refused(ALREADY_ANSWERED)
        if request.owner_question != number:
            raise Refused(NEWER_QUESTION)
        return unclear

    async def answer_owner(self, request_id: int, number: int, owner: Member | None) -> None:
        """Save the answer for all items in the question. No owner means common."""
        for item in self.items_in_question(request_id, number):
            await self._set_owner(item, _ownership_for(owner), owner)

    def can_mark(self, item: CartItem) -> bool:
        """While a question is open, only the person who was asked decides who the item is for."""
        if not self._is_flatmate:
            return False
        if waits_for_recent_answer(item):
            return self.can_answer_recent(item)
        is_decided = item.ownership != Ownership.UNKNOWN
        return is_decided or self._may_answer(who_answers_owner(item.request))

    async def correct_owner(self, item: CartItem, owner: Member | None) -> None:
        """Change who an item is for. No owner means common."""
        self._require_flatmate()
        if not self.can_mark(item):
            raise Refused(ONLY_REQUESTER)
        if is_for(item, _ownership_for(owner), owner):
            raise Refused("This item is already marked like this.")
        await self._set_owner(item, _ownership_for(owner), owner)

    async def say_not_mine(self, item: CartItem) -> None:
        """The tagged owner says a personal item is not theirs, so it is undecided again."""
        self._require_flatmate()
        if not is_on_list(item):
            raise Refused(NOT_ON_LIST)
        if not is_same_person(self.person, item.owner):
            raise Refused("Sorry, only the person this item is marked for can tap this.")
        await self._set_owner(item, Ownership.UNKNOWN, None)

    async def remove_flatmate(self, member: Member) -> None:
        """This person is not a flatmate any more. Ask others what they would have answered."""
        for item in self.items:
            if is_same_person(item.owner, member):
                await self._set_owner(item, Ownership.UNKNOWN, None)
            elif is_same_person(item.request.member, member) and not is_ready(item):
                self._mark_changed(item)

    async def _set_owner(self, item: CartItem, ownership: Ownership, owner: Member | None) -> None:
        has_other_stock = not _has_stock_of(item, owner)
        item.ownership = ownership
        item.owner = owner
        item.owner_member_id = owner.id if owner else None
        if has_other_stock:  # an earlier answer was about the other stock
            await self._check_recent(item)
        if ownership != Ownership.UNKNOWN and self._is_listed_twice(item):
            item.recent_check = RecentCheck.SKIPPED
            self._already_listed.append(item.name)
        self._mark_changed(item)

    def _is_listed_twice(self, item: CartItem) -> bool:
        return any(
            other is not item
            and other.canonical_name == item.canonical_name
            and is_for(other, item.ownership, item.owner)
            for other in self.items
        )

    # --- Checks and results ---

    @property
    def _is_flatmate(self) -> bool:
        return isinstance(self.person, Member)

    def _require_flatmate(self) -> None:
        role = Role(self.person.role) if self._is_flatmate else Role.COOK
        if reason := refusal(role, Action.MARK_ITEMS):
            raise Refused(reason)

    def _may_answer(self, person: Person | None) -> bool:
        """Check if this is the person who was asked. None means any flatmate."""
        return self._is_flatmate if person is None else is_same_person(self.person, person)

    def _require_answer_from(self, person: Person | None) -> None:
        if person is None:
            self._require_flatmate()
        elif not self._may_answer(person):
            raise Refused(ONLY_REQUESTER)

    def _mark_changed(self, item: CartItem) -> None:
        self._changed = True
        self._touched.append(item)

    async def finish(self) -> ListUpdate:
        """Decide which questions to ask now, and close the list if nothing is left on it."""
        questions = self._next_questions()
        if self._changed and not self.items:
            self.cart.stage = CartStage.CANCELLED
        await self.carts.session.flush()
        return ListUpdate(self._changed, self.items, questions, self._already_listed)

    def _next_questions(self) -> list[Question]:
        questions = []
        requests = {item.request_id: item.request for item in self._touched}
        for request in requests.values():
            touched = [item for item in self._touched if item.request is request]
            items = [item for item in self.items if item.request is request]
            if any(waits_for_recent_answer(item) for item in touched):
                asked = [item for item in items if waits_for_recent_answer(item)]
                person = who_answers_recent(request)
                questions.append(Question(QuestionKind.RECENT, request, asked, person, 0))
            if any(waits_for_owner(item) for item in touched):
                request.owner_question += 1
                unclear = [item for item in items if waits_for_owner(item)]
                person = who_answers_owner(request)
                questions.append(
                    Question(QuestionKind.OWNER, request, unclear, person, request.owner_question)
                )
        return questions


def _ownership_for(owner: Member | None) -> Ownership:
    return Ownership.PERSONAL if owner else Ownership.COMMON
