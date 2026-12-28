"""Tests for the calculations: everyone's share, and few payments that settle all debts."""

import random

import pytest

from saarthi.domain.splitting import (
    Cost,
    Payment,
    Share,
    combine_debts,
    divide_discount,
    split_order,
)
from saarthi.money import divide_equally, divide_in_proportion

AMAN, BELA, CHARU, DEV = 1, 2, 3, 4
FLAT = [AMAN, BELA, CHARU, DEV]


def _totals(shares: dict[int, Share]) -> dict[int, int]:
    return {person: share.total_paise for person, share in shares.items()}


# --- One order ---


def test_worked_example_first_order() -> None:
    costs = [Cost(400_00, None), Cost(120_00, CHARU)]
    shares = split_order(costs, 20_00, FLAT, FLAT)
    assert shares[AMAN] == shares[BELA] == shares[DEV] == Share(100_00, 0, 5_00)
    assert shares[CHARU] == Share(100_00, 120_00, 5_00)


def test_coupon_example() -> None:
    prices = [400_00, 100_00]
    common, personal = divide_in_proportion(50_00, prices)
    assert (prices[0] - common, prices[1] - personal) == (360_00, 90_00)


@pytest.mark.parametrize(
    ("amount", "people", "parts"),
    [
        (100_00, 3, [33_34, 33_33, 33_33]),
        (101, 3, [34, 34, 33]),
        (2, 3, [1, 1, 0]),
        (0, 2, [0, 0]),
        (0, 0, []),
    ],
)
def test_divide_equally(amount: int, people: int, parts: list[int]) -> None:
    assert divide_equally(amount, people) == parts


def test_amount_without_people_is_an_error() -> None:
    with pytest.raises(ValueError):
        divide_equally(1, 0)


def test_extra_paise_start_with_the_buyer() -> None:
    people = [CHARU, AMAN, BELA, DEV]  # Charu is the buyer
    shares = split_order([Cost(100_02, None)], 1, people, people)
    assert [share.common_paise for share in shares.values()] == [25_01, 25_01, 25_00, 25_00]
    # The extra paisa of the fee is for the next person, not for the buyer again.
    assert [share.fees_paise for share in shares.values()] == [0, 0, 1, 0]


def test_total_that_divides_evenly_is_divided_evenly() -> None:
    people = [BELA, CHARU, DEV]
    shares = split_order([Cost(300_00, None), Cost(100_00, None)], 20_00, people, people)
    assert _totals(shares) == {BELA: 140_00, CHARU: 140_00, DEV: 140_00}


def test_several_common_items_are_added_before_they_are_divided() -> None:
    shares = split_order([Cost(1, None)] * 4, 0, FLAT, FLAT)
    assert _totals(shares) == dict.fromkeys(FLAT, 1)


def test_extra_paisa_of_a_discount_evens_out() -> None:
    """Aman pays the extra paisa of the fee, so the extra paisa of the discount is theirs too."""
    discounts = divide_discount(1, [50_00, 50_00], turns=[2, 0])  # Bela's soap comes first
    assert discounts == [0, 1]
    costs = [Cost(50_00 - discounts[0], BELA), Cost(50_00 - discounts[1], AMAN)]
    assert _totals(split_order(costs, 1, FLAT, FLAT)) == {
        AMAN: 50_00,
        BELA: 50_00,
        CHARU: 0,
        DEV: 0,
    }


def test_people_with_the_same_items_pay_the_same() -> None:
    """Whatever the order of the items, two people never differ by more than one paisa."""
    chance = random.Random(8)
    for _ in range(5000):
        people = FLAT[: chance.randint(1, 4)]
        buyer = chance.choice(people)
        people.sort(key=lambda person: person != buyer)
        same = [chance.choice([1, 50_00, chance.randint(1, 99_99)]) for _ in range(3)]
        twins = [person for person in people if chance.random() < 0.7]
        items = [(price, person) for person in twins for price in same]
        items += [(chance.randint(1, 500_00), None) for _ in range(chance.randint(0, 3))]
        if not items:
            continue
        chance.shuffle(items)
        prices = [price for price, _ in items]
        turns = [people.index(owner) if owner else -1 for _, owner in items]
        discount = chance.choice([0, chance.randint(0, 9), chance.randint(0, sum(prices))])
        parts = divide_discount(discount, prices, turns)
        assert sum(parts) == discount
        for price, part in zip(prices, parts, strict=True):  # still in proportion
            assert abs(part * sum(prices) - discount * price) < sum(prices)
        costs = [
            Cost(price - part, owner) for (price, owner), part in zip(items, parts, strict=True)
        ]
        fees = chance.choice([0, 1, 20_00, chance.randint(0, 99_99)])
        shares = _totals(split_order(costs, fees, people, people))
        assert sum(shares.values()) == sum(prices) - discount + fees
        for group in (twins, [person for person in people if person not in twins]):
            paid = [shares[person] for person in group]
            assert not paid or max(paid) - min(paid) <= 1


def test_fees_of_an_order_with_only_personal_items() -> None:
    shares = split_order([Cost(50_00, BELA), Cost(10_00, DEV)], 35_01, FLAT, FLAT)
    assert _totals(shares) == {AMAN: 0, BELA: 67_51, CHARU: 0, DEV: 27_50}


def test_fees_with_any_common_item_are_for_everyone() -> None:
    shares = split_order([Cost(500_00, BELA), Cost(4, None)], 8, FLAT, FLAT)
    assert _totals(shares) == {AMAN: 3, BELA: 500_03, CHARU: 3, DEV: 3}


def test_owner_who_left_pays_only_for_their_own_item() -> None:
    shares = split_order([Cost(90, None), Cost(50, DEV)], 30, FLAT, [AMAN, BELA, CHARU])
    assert _totals(shares) == {AMAN: 40, BELA: 40, CHARU: 40, DEV: 50}


def test_buyer_who_left_pays_nothing_for_the_others() -> None:
    shares = split_order([Cost(10, None)], 0, FLAT, [BELA, CHARU, DEV])
    assert _totals(shares) == {AMAN: 0, BELA: 4, CHARU: 3, DEV: 3}


def _random_order(chance: random.Random) -> tuple[list[Cost], int, list[int], list[int]]:
    people = chance.sample(range(1, 100), chance.randint(1, 9))
    active = [person for person in people if chance.random() < 0.8] or people[:1]
    prices = [chance.randint(1, 900_00) for _ in range(chance.randint(1, 12))]
    discounts = divide_in_proportion(chance.randint(0, sum(prices)), prices)
    costs = [
        Cost(price - discount, chance.choice([None, None, *people]))
        for price, discount in zip(prices, discounts, strict=True)
    ]
    return costs, chance.choice([0, 1, 20_00, chance.randint(0, 99_99)]), people, active


def test_random_orders_are_split_exactly() -> None:
    chance = random.Random(5)
    for _ in range(3000):
        costs, fees, people, active = _random_order(chance)
        shares = split_order(costs, fees, people, active)
        total = sum(cost.paise for cost in costs) + fees
        assert sum(share.total_paise for share in shares.values()) == total
        assert all(type(share.total_paise) is int for share in shares.values())
        assert all(share.common_paise >= 0 and share.fees_paise >= 0 for share in shares.values())
        commons = [shares[person].common_paise for person in people if person in active]
        assert commons == sorted(commons, reverse=True)  # extra paise go to the first people
        assert max(commons) - min(commons) <= 1
        for person in people:
            own = sum(cost.paise for cost in costs if cost.owner_id == person)
            assert shares[person].personal_paise == own
            if person not in active:
                assert shares[person].common_paise == 0


def test_smaller_costs_never_lead_to_a_larger_share() -> None:
    """So a refund only gives money back, and nobody ever has to pay more because of one."""
    chance = random.Random(6)
    for _ in range(1000):
        costs, fees, people, active = _random_order(chance)
        before = split_order(costs, fees, people, active)
        for _ in range(4):
            costs = [Cost(chance.randint(0, cost.paise), cost.owner_id) for cost in costs]
            after = split_order(costs, fees, people, active)
            assert all(after[p].total_paise <= before[p].total_paise for p in people)
            before = after


# --- Combining debts ---


def test_worked_example_settlement() -> None:
    balances = {AMAN: 385_00, BELA: 45_00, CHARU: -275_00, DEV: -155_00}
    assert combine_debts(balances) == [
        Payment(CHARU, AMAN, 275_00),
        Payment(DEV, AMAN, 110_00),
        Payment(DEV, BELA, 45_00),
    ]


def test_debts_in_both_directions_become_one_payment() -> None:
    assert combine_debts({BELA: 100_00 - 40_00, DEV: 40_00 - 100_00}) == [Payment(DEV, BELA, 60_00)]


def test_same_amounts_follow_the_joining_order() -> None:
    balances = {AMAN: -50, BELA: 50, CHARU: -50, DEV: 50}
    assert combine_debts(balances) == [Payment(AMAN, BELA, 50), Payment(CHARU, DEV, 50)]


def test_nothing_to_combine() -> None:
    assert combine_debts({}) == combine_debts({AMAN: 0, BELA: 0}) == []


def test_balances_that_cannot_be_right() -> None:
    with pytest.raises(ValueError):
        combine_debts({AMAN: 5, BELA: -4})


def test_random_debts_are_settled_with_few_payments() -> None:
    chance = random.Random(7)
    for _ in range(3000):
        count = chance.randint(1, 10)
        amounts = [chance.choice([0, chance.randint(-500_00, 500_00)]) for _ in range(count)]
        balances = dict(enumerate([*amounts, -sum(amounts)]))
        payments = combine_debts(balances)
        left = dict(balances)
        for payment in payments:
            assert payment.paise > 0
            assert balances[payment.payer_id] < 0 < balances[payment.receiver_id]
            left[payment.payer_id] += payment.paise
            left[payment.receiver_id] -= payment.paise
        assert not any(left.values())
        in_debt = sum(1 for balance in balances.values() if balance)
        assert len(payments) <= max(0, in_debt - 1)
