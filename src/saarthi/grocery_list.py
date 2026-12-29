"""The rules of the open grocery list: who may answer what, and what happens to an item next.

Buttons and the agent's tools both use GroceryList, so they always follow the same rules. A method
raises Refused if the person may not do something. Nothing is saved until the caller commits.
"""

from dataclasses import dataclass, field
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
from saarthi.domain.amounts import Amount, combine_amounts, describe_packs
from saarthi.domain.inventory import (
    check_recent_inventory,
    is_part_of,
    names_match,
    normalize_item_name,
)
from saarthi.domain.schemas import InventorySnapshot, RequestedItem
from saarthi.permissions import Action, Refused, Role, refusal
from saarthi.savings import add_repeat_purchase

Person = Member | Cook

NOT_ON_LIST = "This item is not on the open list any more."
ALREADY_ANSWERED = "This question has already been answered."
ONLY_REQUESTER = "Sorry, only the person who asked for this item can answer."
NEWER_QUESTION = "There is a newer question about these items. Please answer that one."
NOTHING_TO_REMOVE = "There is no {name} on the list."
IN_AN_ORDER = "It is too late to remove {name}, because it is in an order that waits for payment."
WHICH_ONE = "Which one should I remove: {items}? Please write the item and who it is for."
NOT_ADDED = (
    "There is no new {name} on the list, because the message also removed {item}. "
    "If you need it, please ask again."
)
MAX_CHOICES = 5  # in WHICH_ONE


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
    is_new: bool = True  # False if it was asked before, but maybe not everybody has seen it


@dataclass
class ListUpdate:
    """What the group should be told after a message or a button tap."""

    must_post: bool  # the list changed, or the group has not seen all of it
    items: list[CartItem]  # everything on the list now
    questions: list[Question]
    already_listed: list[CartItem]  # asked for again, or joined with the same item
    cart_id: int | None  # None if the flat has no open list
    # What this message or tap did:
    removed: list[CartItem] = field(default_factory=list)
    added: list[CartItem] = field(default_factory=list)
    found: list[CartItem] = field(default_factory=list)  # so they are not needed
    still_needed: list[CartItem] = field(default_factory=list)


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
    """Return the person who asked, or None (any flatmate) if they have left or were replaced."""
    person = request.cook or request.member
    return person if person.is_active else None


def who_answers_owner(request: Request) -> Person | None:
    """Return the flatmate who asked, or None (any flatmate) if the cook asked."""
    return None if request.source == Role.COOK else who_answers_recent(request)


def is_for(item: CartItem, ownership: Ownership, owner: Member | None) -> bool:
    return item.ownership == ownership and _has_stock_of(item, owner)


def _has_stock_of(item: CartItem, owner: Member | None) -> bool:
    """Check if an item is compared with this owner's own stock, or with the flat's for None."""
    return item.owner_member_id == (owner.id if owner else None)


def describe_whose(item: CartItem) -> str:
    """Return an item with who it is for, such as "milk (common)" or "milk (for Charu)"."""
    if item.owner:
        whose = f"for {item.owner.name}"
    elif item.ownership == Ownership.COMMON:
        whose = "common"
    else:
        whose = f"asked for by {(item.request.cook or item.request.member).name}"
    return f"{item.name} ({whose})"


def is_same_person(first: Person | None, second: Person | None) -> bool:
    return type(first) is type(second) and first is not None and first.id == second.id


# --- The list ---


@dataclass
class GroceryList:
    """One flat's open list, as used by one person."""

    carts: CartRepository
    household: Household
    person: Person | None  # None after a restart, when nobody asked for anything
    cart: Cart | None
    all_items: list[CartItem]  # what people asked for
    extra_items: list[CartItem]  # what Saarthi added to avoid a fee
    new_request: Request | None = None  # the message being read now, once it adds an item
    _changed: bool = False
    _touched: list[CartItem] = field(default_factory=list)  # may need a question now
    _unseen: list[CartItem] = field(default_factory=list)  # may have a question nobody has seen
    _already_listed: list[CartItem] = field(default_factory=list)
    _answered: list[CartItem] = field(default_factory=list)  # found or needed, in this message
    _found: list[CartItem] = field(default_factory=list)  # in this message
    _removed: list[CartItem] = field(default_factory=list)  # in this message
    _not_wanted: set[str] = field(default_factory=set)  # names this message wants to remove

    @classmethod
    async def load(
        cls, session: AsyncSession, household: Household, person: Person | None
    ) -> "GroceryList":
        carts = CartRepository(session)
        cart = await carts.find_open_cart(household.id)
        items = await carts.list_items(cart) if cart else []
        asked_for = [item for item in items if not item.is_fee_filler]
        extra = [item for item in items if item.is_fee_filler]
        return cls(carts, household, person, cart, asked_for, extra)

    @property
    def items(self) -> list[CartItem]:
        return [item for item in self.all_items if is_on_list(item)]

    @property
    def shown_extra_items(self) -> list[CartItem]:
        """Return the extra item if the cart with prices shows one."""
        has_prices = self.cart is not None and self.cart.stage == CartStage.OPEN
        return [item for item in self.extra_items if has_prices and is_on_list(item)]

    @property
    def shows_something(self) -> bool:
        return bool(self.items or self.shown_extra_items)

    def find_item(self, item_id: int) -> CartItem:
        """Find an item by the ID in a button. Only this flat's open list is searched."""
        for item in self.all_items:
            if item.id == item_id:
                return item
        raise Refused(NOT_ON_LIST)

    def find_named(self, name: str) -> list[CartItem]:
        """Return items with this name, or with a similar name if there is no exact match."""
        key = normalize_item_name(name)
        exact = [item for item in self.items if item.name == key]
        return exact or [item for item in self.items if names_match(item.name, name)]

    def is_own_request(self, item: CartItem) -> bool:
        return is_same_person(self.person, who_answers_recent(item.request))

    # --- Adding ---

    async def add(
        self,
        name: str,
        amount: Amount | None,
        ownership: Ownership,
        owner: Member | None,
    ) -> None:
        """Add an item by its standard name, if it is not on the list for the same purpose."""
        for item in [item for item in self._answered if item.name == name]:
            if not is_on_list(item) and _has_stock_of(item, owner):
                return  # "found the oil" already says what to do with the oil
            if is_on_list(item) and self._is_same_wish(item, ownership, owner):
                await self._take_answer(item, amount, ownership, owner)
                return  # "still needed, 3 packets"
        if name in self._not_wanted:
            self._refuse_removed(name, ownership, owner)
            return
        same_name = [item for item in self.items if item.name == name]
        for item in same_name:
            if self._is_answer(item, ownership, owner):
                await self._take_answer(item, amount, ownership, owner)
                return
        for item in same_name:
            if self._is_repeat(item, ownership, owner):
                self._change_amount(item, amount)
                self._already_listed.append(item)
                if self.is_own_request(item):
                    self._touched.append(item)  # asks an open question again
                return

        quantity, unit = amount or (None, None)
        item = CartItem(
            request=await self._get_new_request(),
            name=name,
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

    def _is_answer(self, item: CartItem, ownership: Ownership, owner: Member | None) -> bool:
        """Check if asking again for this item answers an open question about it.

        After "is it still needed?" it means that it is. After "common or personal?", it can say
        who the item is for. A question that this same message has just caused does not count,
        because nobody has seen it yet.
        """
        if item.request is self.new_request:
            return False
        says_who = ownership != Ownership.UNKNOWN
        if says_who and item.ownership == Ownership.UNKNOWN:
            return self.is_own_request(item) and self.can_mark(item)
        is_same_purpose = not says_who or is_for(item, ownership, owner)
        return is_same_purpose and self.can_answer_recent(item)

    def _is_same_wish(self, item: CartItem, ownership: Ownership, owner: Member | None) -> bool:
        """Check if this says nothing else about who a still needed item is for."""
        if item.ownership == Ownership.UNKNOWN or ownership == Ownership.UNKNOWN:
            return True
        # "Common" says nothing here if it is from the cook, because their items normally are.
        is_from_cook = ownership == Ownership.COMMON and not self._is_flatmate
        return is_from_cook or is_for(item, ownership, owner)

    async def _take_answer(
        self,
        item: CartItem,
        amount: Amount | None,
        ownership: Ownership,
        owner: Member | None,
    ) -> None:
        self._change_amount(item, amount)
        if waits_for_recent_answer(item):
            await self.answer_recent(item, still_needed=True)
        is_new = item.ownership == Ownership.UNKNOWN and ownership != Ownership.UNKNOWN
        if is_new and self.can_mark(item):
            await self._set_owner(item, ownership, owner)

    def _change_amount(self, item: CartItem, new: Amount | None) -> None:
        """Use the amount that somebody says when they ask for an item again."""
        old = _amount_of(item)
        amount = combine_amounts(old, new, is_correction=self.is_own_request(item))
        if amount != old:
            item.quantity, item.unit = amount
            self._changed = True

    def _is_repeat(self, item: CartItem, ownership: Ownership, owner: Member | None) -> bool:
        # Two people may each want their own, so an undecided item is only a repeat for its sender.
        is_other_persons = ownership == Ownership.UNKNOWN and not self.is_own_request(item)
        return is_for(item, ownership, owner) and not is_other_persons

    async def _get_new_request(self) -> Request:
        if self.new_request is None:
            if self.cart is None:
                self.cart = await self.carts.open_cart(self.household.id)
            is_cook = isinstance(self.person, Cook)
            self.new_request = Request(
                cart_id=self.cart.id,
                source=Role.COOK if is_cook else Role.FLATMATE,
                member=None if is_cook else self.person,
                cook=self.person if is_cook else None,
                owner_question=0,
            )
        return self.new_request

    async def _check_recent(self, item: CartItem) -> None:
        """Compare a personal item with its owner's own stock, and others with the flat's."""
        owner_id = item.owner.id if item.owner else None
        for ordered in await self.carts.list_being_ordered(self.household.id, owner_id):
            if names_match(item.name, ordered.name):
                item.recent_check = RecentCheck.ASKED
                item.recent_purchase = f"{ordered.name} ({ordered.packs} x {ordered.pack_size})"
                item.bought_days_ago = None
                item.recent_order_item_id = ordered.id
                return
        stock = await self.carts.list_stock_of(self.household.id, owner_id)
        purchases = [
            InventorySnapshot(
                name=bought.name,
                amount=describe_packs(bought.packs, bought.pack_amount, bought.pack_unit),
                last_purchased_at=bought.last_bought_at,
                estimated_days_supply=bought.expected_days,
                order_item_id=bought.order_item_id,
            )
            for bought in stock
        ]
        hits = check_recent_inventory([RequestedItem(name=item.name)], purchases).duplicate_hits
        if not hits:
            item.recent_check = RecentCheck.CLEAR
            item.recent_purchase = item.bought_days_ago = item.recent_order_item_id = None
            return
        [hit] = hits
        item.recent_check = RecentCheck.ASKED
        item.recent_purchase = f"{hit.inventory_name} ({hit.amount_bought})"
        item.bought_days_ago = hit.days_since_purchase
        item.recent_order_item_id = hit.order_item_id

    async def check_again(self) -> None:
        """Something was bought after these items were added, so some may not be needed now."""
        for item in self.items:
            if item.recent_check == RecentCheck.CLEAR:
                await self._check_recent(item)
                if waits_for_recent_answer(item):
                    self._mark_changed(item)

    # --- Removing ---

    async def remove(
        self, name: str, ownership: Ownership, owner: Member | None, is_clear: bool
    ) -> None:
        """Take an item off the list, or raise Refused with the question which one is meant.

        Ownership and owner are what the message says about the item, or unknown. If it says
        something that code could not confirm, it is not clear. This must run before the message
        adds anything, because a message cannot add what it removes.
        """
        key = normalize_item_name(name)
        self._not_wanted.add(key)
        similar = [item for item in self._shown_items() if is_part_of(name, item.name)]
        if not similar:
            raise Refused(await self._why_not_there(name))
        exact = [item for item in similar if item.name == key]
        chosen = _choose_meant(exact or similar, ownership, owner)
        if len(chosen) > 1:
            chosen = [item for item in chosen if self._may_remove(item)] or chosen
        if not any(map(self._may_remove, chosen or similar)):
            self._require_flatmate(Action.REMOVE_ITEMS_OF_OTHERS)
        # Without an owner in the message, "milk" can also mean "milk chocolate".
        is_guess = ownership == Ownership.UNKNOWN and (len(similar) > 1 or not exact)
        if not is_clear or len(chosen) != 1 or (is_guess and self._is_for_someone_else(chosen[0])):
            items = " or ".join(describe_whose(item) for item in (chosen or similar)[:MAX_CHOICES])
            raise Refused(WHICH_ONE.format(items=items))
        [item] = chosen
        if is_on_list(item):  # or this same message has already taken it off
            await self._take_off(item)

    def _shown_items(self) -> list[CartItem]:
        """Return what the group sees on the list, and what this same message took off it.

        So after "remove the common milk", a second call does not take Charu's milk instead.
        """
        gone = [item for item in (*self._answered, *self._removed) if not is_on_list(item)]
        return [*self.items, *self.shown_extra_items, *dict.fromkeys(gone)]

    def has_shown(self, name: str) -> bool:
        """Check if remove() would find something with this name."""
        return any(is_part_of(name, item.name) for item in self._shown_items())

    async def _why_not_there(self, name: str) -> str:
        for cart in await self.carts.list_unfinished(self.household.id):
            if cart.stage == CartStage.ORDERING:
                for item in await self.carts.list_items(cart):
                    if is_on_list(item) and is_part_of(name, item.name):
                        return IN_AN_ORDER.format(name=item.name)
        return NOTHING_TO_REMOVE.format(name=name)

    def _may_remove(self, item: CartItem) -> bool:
        return self._is_flatmate or (not item.is_fee_filler and self.is_own_request(item))

    def _is_for_someone_else(self, item: CartItem) -> bool:
        return item.owner is not None and not is_same_person(item.owner, self.person)

    async def _take_off(self, item: CartItem) -> None:
        if waits_for_recent_answer(item):  # the question stopped a repeat purchase
            await add_repeat_purchase(self.carts.session, self.household.id, item)
        item.recent_check = RecentCheck.SKIPPED
        self._not_wanted.add(item.name)
        self._removed.append(item)
        self._changed = True

    def _refuse_removed(self, name: str, ownership: Ownership, owner: Member | None) -> None:
        """Say that nothing was added, if the message can want it for someone else instead."""
        removed = [item for item in self._removed if names_match(item.name, name)]
        is_other_purpose = not any(is_for(item, ownership, owner) for item in removed)
        # After "no milk", the model sometimes also adds milk. Nobody needs to hear about that.
        is_wanted = ownership != Ownership.UNKNOWN or any(item.owner for item in removed)
        if removed and is_wanted and is_other_purpose:
            raise Refused(NOT_ADDED.format(item=describe_whose(removed[0]), name=name))

    # --- Found it, or still needed? ---

    def can_answer_recent(self, item: CartItem) -> bool:
        return waits_for_recent_answer(item) and self._may_answer(who_answers_recent(item.request))

    async def answer_recent(self, item: CartItem, still_needed: bool) -> None:
        if not waits_for_recent_answer(item):
            raise Refused(ALREADY_ANSWERED)
        self._require_answer_from(who_answers_recent(item.request))
        item.recent_check = RecentCheck.NEEDED if still_needed else RecentCheck.SKIPPED
        if not still_needed:
            self._found.append(item)
            await add_repeat_purchase(self.carts.session, self.household.id, item)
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
        if not is_on_list(item):
            return  # this same message has just taken it off the list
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

    def leave_out_questions_to(self, cook: Cook) -> list[CartItem]:
        """This person is not the cook any more. Return what they were asked about."""
        asked = [
            item
            for item in self.items
            if waits_for_recent_answer(item) and is_same_person(item.request.cook, cook)
        ]
        for item in asked:
            item.recent_check = RecentCheck.SKIPPED
            self._changed = True
        return asked

    async def _set_owner(self, item: CartItem, ownership: Ownership, owner: Member | None) -> None:
        has_other_stock = not _has_stock_of(item, owner)
        item.ownership = ownership
        item.owner = owner
        item.owner_member_id = owner.id if owner else None
        if has_other_stock:  # an earlier answer was about the other stock
            await self._check_recent(item)
        self._mark_changed(item)
        if ownership != Ownership.UNKNOWN:
            for other in self.items:
                is_same_item = other.name == item.name
                if other is not item and is_same_item and is_for(other, ownership, owner):
                    self._join(item, other)
                    return

    def _join(self, item: CartItem, other: CartItem) -> None:
        """Keep only one of two items that are the same and for the same person."""
        kept, left_out = other, item
        if item.recent_check == RecentCheck.NEEDED and waits_for_recent_answer(other):
            kept, left_out = item, other  # somebody has already looked for it
        first, second = sorted((item, other), key=lambda one: one.id)
        is_correction = is_same_person(
            who_answers_recent(first.request), who_answers_recent(second.request)
        )
        amount = combine_amounts(_amount_of(first), _amount_of(second), is_correction)
        kept.quantity, kept.unit = amount or (None, None)
        left_out.recent_check = RecentCheck.SKIPPED
        self._already_listed.append(kept)

    def join_repeats(self) -> None:
        """After two lists were joined, keep only one of the items that are on both."""
        for item in self.items:
            for other in self.items:
                is_same_item = other.id < item.id and other.name == item.name
                is_decided = item.ownership != Ownership.UNKNOWN
                if is_same_item and is_decided and is_for(other, item.ownership, item.owner):
                    self._join(item, other)
                    break

    # --- The extra item that avoids a fee ---

    def remove_extra(self, item_id: int) -> None:
        """Leave out the extra item. It stays saved as skipped, so no other one is suggested."""
        self._require_flatmate(Action.REMOVE_EXTRA_ITEM)
        for item in self.extra_items:
            if item.id == item_id and is_on_list(item):
                item.recent_check = RecentCheck.SKIPPED
                self._changed = True
                return
        raise Refused(NOT_ON_LIST)

    # --- Checks and results ---

    def price_again(self) -> None:
        """The buyer changed, and prices can differ between accounts."""
        self._changed = self.cart is not None

    @property
    def _is_flatmate(self) -> bool:
        return isinstance(self.person, Member)

    def _require_flatmate(self, action: Action = Action.MARK_ITEMS) -> None:
        role = Role(self.person.role) if self._is_flatmate else Role.COOK
        if reason := refusal(role, action):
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
        """Decide which questions to ask now, and close the list if nothing is left on it.

        A changed list goes back to collecting, because its old prices do not count any more.
        """
        if self._changed and not self.cart.is_posted:
            self._unseen = self.items  # also ask what Telegram refused before
        questions = self._next_questions()
        # A question also brings back a list that the group has not seen completely.
        must_post = self._changed or bool(questions and not self.cart.is_posted)
        if self._changed or questions:
            self.cart.is_posted = False
        if self._changed:
            self.cart.stage = CartStage.COLLECTING if self.items else CartStage.CANCELLED
            self.cart.forget_prices()
        await self.carts.session.flush()
        cart_id = self.cart.id if self.cart else None
        return ListUpdate(
            must_post,
            self.items,
            questions,
            self._already_listed,
            cart_id,
            removed=self._removed,
            added=[item for item in self.items if item.request is self.new_request],
            found=self._found,
            still_needed=[i for i in self._answered if i.recent_check == RecentCheck.NEEDED],
        )

    async def ask_again(self) -> ListUpdate:
        """Return the list with all open questions, because the group may not have seen them."""
        self._unseen = self.items
        update = await self.finish()
        update.must_post = True
        return update

    def _next_questions(self) -> list[Question]:
        questions = []
        requests = {item.request_id: item.request for item in self._unseen or self._touched}
        for request in requests.values():
            touched = [item for item in self._touched if item.request is request]
            unseen = [item for item in self._unseen if item.request is request]
            items = [item for item in self.items if item.request is request]
            if any(waits_for_recent_answer(item) for item in touched + unseen):
                is_new = any(waits_for_recent_answer(item) for item in touched)
                asked = [item for item in items if waits_for_recent_answer(item)]
                person = who_answers_recent(request)
                questions.append(Question(QuestionKind.RECENT, request, asked, person, 0, is_new))
            if any(waits_for_owner(item) for item in touched + unseen):
                is_new = any(waits_for_owner(item) for item in touched)
                if is_new or request.owner_question == 0:  # or the buttons still count
                    request.owner_question += 1
                unclear = [item for item in items if waits_for_owner(item)]
                number, person = request.owner_question, who_answers_owner(request)
                questions.append(
                    Question(QuestionKind.OWNER, request, unclear, person, number, is_new)
                )
        return questions


def _amount_of(item: CartItem) -> Amount | None:
    return None if item.quantity is None else (item.quantity, item.unit)


def _choose_meant(
    items: list[CartItem], ownership: Ownership, owner: Member | None
) -> list[CartItem]:
    """Return the items that fit to what a message says, or nothing if it disagrees with all."""
    if ownership == Ownership.UNKNOWN:
        return items

    def is_exactly(item: CartItem) -> bool:
        return is_for(item, ownership, owner)

    def is_requested_by_owner(item: CartItem) -> bool:
        return item.owner is None and is_same_person(item.request.member, owner)

    def is_undecided(item: CartItem) -> bool:
        return item.ownership == Ownership.UNKNOWN

    for fits in (is_exactly, is_requested_by_owner, is_undecided):
        if meant := [item for item in items if fits(item)]:
            return meant
    return []


def _ownership_for(owner: Member | None) -> Ownership:
    return Ownership.PERSONAL if owner else Ownership.COMMON
