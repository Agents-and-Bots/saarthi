"""Remembers what was already shown about a cart, so one refused message does not repeat the others.

This is only kept while Saarthi runs. After a restart nothing is known, so everything that the
database does not call posted is shown again. That is safer than losing a question.
"""

from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from saarthi.db.models import Cart, CartItem, Cook
from saarthi.grocery_list import Person, Question, QuestionKind


@dataclass
class _Asked:
    person: tuple[bool, int] | None
    number: int
    items: set[Any]


@dataclass
class SeenCart:
    questions: dict[tuple[int, QuestionKind], _Asked] = field(default_factory=dict)
    # True while something is missing in the chat and this object knows what. If the database calls
    # a cart not posted for another reason, every open question is asked again.
    is_pending: bool = False
    # The list that was posted while a question was refused, so only the question is missing.
    posted_list: Any = None

    def remember(self, question: Question, was_asked: bool) -> None:
        key = (question.request.id, question.kind)
        self.questions.pop(key, None)
        if was_asked:
            self.questions[key] = _describe(question)

    def shows(self, question: Question) -> bool:
        """Check if this question does not have to be asked again."""
        if question.is_new or not self.is_pending:
            return False
        old, new = self.questions.get((question.request.id, question.kind)), _describe(question)
        if old is None:
            return False
        return (old.person, old.number) == (new.person, new.number) and new.items <= old.items


SeenCarts = defaultdict[int, SeenCart]


def get_seen_carts(bot_data: dict[str, Any]) -> SeenCarts:
    """Return what was shown, by the ID of the cart."""
    return bot_data.setdefault("seen_carts", defaultdict(SeenCart))


def describe_list(cart: Cart, items: list[CartItem]) -> Any:
    """Return everything that decides what a posted list looks like."""
    states = [
        (item.id, item.recent_check, item.ownership, item.owner_member_id, item.quantity, item.unit)
        for item in items
    ]
    return cart.stage, cart.version, states


def _describe(question: Question) -> _Asked:
    items = {
        (item.id, item.recent_purchase, item.recent_order_item_id) for item in question.items
    }
    return _Asked(_identify(question.person), question.number, items)


def _identify(person: Person | None) -> tuple[bool, int] | None:
    return (isinstance(person, Cook), person.id) if person else None
