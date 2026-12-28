"""Who pays what. Only calculations with whole paise: nothing here reads or saves anything.

People are given by their ID. Their order decides who pays a paisa more if an amount does not
divide evenly.
"""

from collections import Counter
from collections.abc import Collection
from dataclasses import dataclass

from saarthi.money import divide_equally, divide_in_proportion


@dataclass(frozen=True)
class Cost:
    """What one item costs after the discount."""

    paise: int
    owner_id: int | None  # None for a common item


@dataclass(frozen=True)
class Share:
    """One person's part of an order."""

    common_paise: int = 0
    personal_paise: int = 0
    fees_paise: int = 0

    @property
    def total_paise(self) -> int:
        return self.common_paise + self.personal_paise + self.fees_paise


def split_order(
    costs: list[Cost], fees_paise: int, people: list[int], active: Collection[int]
) -> dict[int, Share]:
    """Return each person's share. Together, the shares are exactly what the order costs.

    `people` is everyone who can have a share: the buyer first, and then in joining order.
    `active` is who is a flatmate. The owner of a personal item pays for it even if they left.
    """
    flatmates = [person for person in people if person in active]
    owners = [person for person in people if any(cost.owner_id == person for cost in costs)]
    has_common = any(cost.owner_id is None for cost in costs)
    common_paise = sum(cost.paise for cost in costs if cost.owner_id is None)
    common = _divide(common_paise, flatmates)
    # Items and fees are divided together. If each were rounded alone, the first person could pay
    # two paise more than the last one, even for a total that divides evenly.
    common_and_fees = _divide(common_paise + fees_paise, flatmates if has_common else owners)
    return {
        person: Share(
            common_paise=common.get(person, 0),
            personal_paise=sum(cost.paise for cost in costs if cost.owner_id == person),
            fees_paise=common_and_fees.get(person, 0) - common.get(person, 0),
        )
        for person in people
    }


def _divide(amount: int, people: list[int]) -> dict[int, int]:
    return dict(zip(people, divide_equally(amount, len(people)), strict=True))


def divide_discount(discount: int, prices: list[int], turns: list[int]) -> list[int]:
    """Return each item's part of a discount, in proportion to its price.

    `turns` says whose item it is: a lower number for someone who pays extra paise earlier. If two
    people have the same items, that person also gets an extra paisa of the discount first. So
    their shares never differ by more than one paisa.
    """
    count: Counter[int] = Counter()  # of the items of each person so far
    places = []
    for i in sorted(range(len(prices)), key=lambda i: prices[i]):
        places.append((count[turns[i]], turns[i], i))  # everyone's first item, then the second ...
        count[turns[i]] += 1
    order = [i for *_, i in sorted(places)]
    parts = divide_in_proportion(discount, [prices[i] for i in order])
    return [part for _, part in sorted(zip(order, parts, strict=True))]


@dataclass(frozen=True)
class Payment:
    payer_id: int
    receiver_id: int
    paise: int


def combine_debts(balances: dict[int, int]) -> list[Payment]:
    """Return a few payments after which nobody owes anything.

    A balance is what a person gets back, or below zero what they owe. All balances together are
    zero. The largest debt is always paid to the person who gets the most. If two are the same,
    the one who comes first in `balances` is first here too.
    """
    if sum(balances.values()) != 0:
        raise ValueError("The balances do not add up to zero")
    left = dict(balances)
    payments = []
    while any(left.values()):
        payer = min(left, key=lambda person: left[person])
        receiver = max(left, key=lambda person: left[person])
        paise = min(-left[payer], left[receiver])
        left[payer] += paise
        left[receiver] -= paise
        payments.append(Payment(payer, receiver, paise))
    return payments
