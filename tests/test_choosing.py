"""Tests for reading pack sizes and choosing a product. The Zepto products are real examples."""

import json
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest

from saarthi.domain.inventory import normalize_item_name
from saarthi.pricing.choosing import (
    MAX_PACKS,
    Problem,
    Wish,
    choose,
    days_it_lasts,
    find_problem,
)
from saarthi.pricing.packs import read_pack_size
from saarthi.shops import Line, Product

SAMPLES = json.loads((Path(__file__).parent / "zepto_samples.json").read_text())


@pytest.mark.parametrize(
    ("text", "sizes"),
    [
        ("500 g", {"g": 500}),
        ("1 kg", {"g": 1000}),
        ("1 ltr", {"ml": 1000}),
        ("1.5 L", {"ml": 1500}),
        ("250ml", {"ml": 250}),
        ("2 x 500 g", {"g": 1000}),
        ("10 x 10 g", {"g": 100}),
        ("3 x 520 ml", {"ml": 1560}),
        ("450 g - 500 g", {"g": 500}),  # little difference, so the larger number
        ("900 g - 1 kg", {"g": 1000}),
        ("450-500 g", {"g": 500}),
        ("450 g - 550 g", {"g": 450}),
        ("500 g to 1 kg", {"g": 500}),
        ("2 x 450 g - 500 g", {"g": 1000}),
        ("80 g or 88 g", {"g": 80}),
        ("1 pc (400 g - 600 g)", {"piece": 1, "g": 400}),
        ("1 pack (2 x 500 g)", {"g": 1000}),
        ("6 x 1 pc (50 g)", {"piece": 6}),  # is that the weight of one, or of all?
        ("6 pcs (300 g)", {"piece": 6}),
        ("1 pack (10 pcs)", {"piece": 10}),
        ("6 pcs", {"piece": 6}),
        ("1,000 g", {"g": 1000}),
        ("1/2 kg", {"g": 500}),
        ("½ kg", {"g": 500}),
        ("1½ kg", {"g": 1500}),
        ("1 1/2 ltr", {"ml": 1500}),
        ("500 g + 100 g", {"g": 600}),
        ("500 g + 100 g free", {"g": 600}),
        ("500 g x 2", {"g": 1000}),
        ("500 g x 2 (1 kg)", {"g": 1000}),
        ("25 bags", {"piece": 25}),
        ("50 Tea Bags", {"piece": 50}),
        ("12 units", {"piece": 12}),
        ("1 dozen", {"piece": 12}),
        # Nothing is guessed.
        ("1/0 kg", {}),
        ("1,5 kg", {}),
        ("500 g + 2 pcs", {}),
        ("2 x 500 g + 100 g", {}),
        ("2 x (500 g)", {}),
        ("2 packs (500 g)", {}),
        ("500 g (400 g)", {}),
        ("500 g - 1 ltr", {}),
        ("2 x 3 x 100 g", {}),
        ("pack of 2", {}),
        ("30 wipes", {}),
        ("1 pack", {}),
        ("0 g", {}),
        ("5 grain", {}),
        ("1 combo", {}),
        ("kg", {}),
        ("", {}),
    ],
)
def test_pack_sizes(text: str, sizes: dict[str, int]) -> None:
    assert read_pack_size(text) == sizes


def _wish(name: str, amount: str | None = None, people: int = 4, *brands: Any) -> Wish:
    quantity, unit = amount.split() if amount else (None, None)
    canonical_name = normalize_item_name(name)
    return Wish(name, canonical_name, quantity and Decimal(quantity), unit, people, brands)


def _product(name: str, pack_size: str, rupees: int, available: int = 9) -> Product:
    return Product(f"{name} {pack_size}", "s", name, pack_size, rupees * 100, available)


def _result(line: Line | None) -> tuple[str, int] | None:
    return (f"{line.product.name}, {line.product.pack_size}", line.packs) if line else None


SMALL_AND_LARGE = [
    _product("Small", "250 g", 25),
    _product("Medium", "500 g", 40),
    _product("Large", "1 kg", 74),
    _product("Huge", "5 kg", 300),
]


@pytest.mark.parametrize(
    ("amount", "expected"),
    [
        ("1 kg", ("Large, 1 kg", 1)),  # the small pack has the lowest price, but not per kg
        ("500 g", ("Medium, 500 g", 1)),
        ("0.25 kg", ("Small, 250 g", 1)),
        ("1250 g", ("Small, 250 g", 5)),  # exactly the amount
        ("600 g", ("Large, 1 kg", 1)),  # no pack fits exactly, so the cheapest that is enough
        ("5 kg", ("Huge, 5 kg", 1)),
        ("40 kg", ("Huge, 5 kg", 8)),
        ("50 kg", None),  # not enough stock
        ("1 l", None),  # litres and kilos are not mixed
    ],
)
def test_packs_that_cover_the_amount(amount: str, expected: Any) -> None:
    assert _result(choose(SMALL_AND_LARGE, _wish("flakes", amount))) == expected


def test_exact_amount_is_better_than_more_for_less_money() -> None:
    products = [_product("Large", "1 kg", 50), _product("Small", "250 g", 30)]
    assert _result(choose(products, _wish("flakes", "500 g"))) == ("Small, 250 g", 2)


def test_wide_range_counts_with_its_smaller_number() -> None:
    products = [_product("Loose", "400 g - 500 g", 20)]
    assert _result(choose(products, _wish("flakes", "500 g"))) == ("Loose, 400 g - 500 g", 2)


def test_narrow_range_is_enough_for_its_larger_number() -> None:
    products = [_product("Loose", "900 g - 1 kg", 20)]
    assert _result(choose(products, _wish("flakes", "1 kg"))) == ("Loose, 900 g - 1 kg", 1)


def test_stock_limits_the_packs() -> None:
    products = [_product("Cheap", "500 g", 10, available=1), _product("Other", "500 g", 40)]
    assert _result(choose(products, _wish("flakes", "1 kg"))) == ("Other, 500 g", 2)


@pytest.mark.parametrize(
    ("name", "amount", "expected"),
    [
        ("bread", "2 pack", ("First, 400 g", 2)),
        ("bread", "2 piece", ("First, 400 g", 2)),  # "2 bread" means two loaves
        ("bread", "0.5 pack", ("First, 400 g", 1)),
        ("bread", "10 pack", None),
        ("soap", None, ("First, 400 g", 1)),  # no amount and no usual amount
        ("lemon", "3 piece", ("First, 400 g", 1)),  # sold by weight
        ("lemon", "12 piece", ("First, 400 g", 2)),
    ],
)
def test_packs_and_pieces(name: str, amount: str | None, expected: Any) -> None:
    products = [_product("First", "400 g", 50), _product("Second", "300 ml", 60)]
    assert _result(choose(products, _wish(name, amount))) == expected


def test_pieces_are_counted_if_the_pack_says_how_many() -> None:
    products = [_product("Tray", "6 pcs", 55), _product("Weighed", "400 g", 10)]
    assert _result(choose(products, _wish("bun", "12 piece"))) == ("Tray, 6 pcs", 2)
    # 60 pieces are not 60 trays.
    assert choose(products[:1], _wish("bun", "60 piece")) is None


@pytest.mark.parametrize(
    ("name", "people", "expected"),
    [
        ("atta", 4, ("Pillsbury Atta/Godihittu - Chakki Fresh, 5 kg", 1)),
        ("atta", 1, ("Superior MP Wheat Atta, 0% Maida | Aashirvaad, 2 kg", 1)),
        ("tomato", 4, ("Tomato Local Combo, 2 x 500 g", 2)),
        ("egg", 4, ("Fresh White Eggs, 6 pcs", 4)),
        ("egg", 1, ("Fresh White Eggs, 6 pcs", 1)),
        ("milk", 4, ("Nandini Toned Fresh Milk | Pouch, 500 ml", 8)),
    ],
)
def test_usual_amounts_with_real_products(name: str, people: int, expected: Any) -> None:
    products = [
        Product(
            p["productVariantId"],
            p["storeProductId"],
            p["name"],
            p["packSize"],
            p["price"],
            p["availableQuantity"],
        )
        for p in SAMPLES[name]
    ]
    assert _result(choose(products, _wish(name, people=people))) == expected


def test_usual_amount_that_cannot_be_covered_becomes_one_pack() -> None:
    products = [_product("Last one", "500 ml", 30, available=1)]
    assert _result(choose(products, _wish("milk"))) == ("Last one, 500 ml", 1)
    assert choose([], _wish("milk")) is None


def test_preferred_brands_come_first_in_their_order() -> None:
    products = [
        _product("Cheap salt", "1 kg", 20),
        _product("Tata Salt", "1 kg", 28),
        _product("Aashirvaad Salt", "1 kg", 30),
    ]
    regular, own = ("Aashirvaad",), ("Tata", "Amul")
    assert _result(choose(products, _wish("salt", "1 kg", 4, regular, own)))[0].startswith("Aash")
    assert _result(choose(products, _wish("salt", "1 kg", 4, (), own)))[0].startswith("Tata")
    assert _result(choose(products, _wish("salt", "1 kg", 4, ("Tat",))))[0].startswith("Cheap")


def test_preferred_brand_without_enough_stock_is_left() -> None:
    products = [_product("Tata Salt", "1 kg", 28, available=1), _product("Other", "1 kg", 40)]
    assert _result(choose(products, _wish("salt", "2 kg", 4, ("Tata",)))) == ("Other, 1 kg", 2)


# --- The first match can be a luxury product ---

SHAMPOOS = [
    _product("Luxury shampoo", "300 ml", 795),
    _product("Good shampoo", "340 ml", 199),
    _product("Cheap shampoo", "80 ml", 60),
    _product("Other shampoo", "180 ml", 230),
]


@pytest.mark.parametrize(("amount", "packs"), [(None, 1), ("2 pack", 2)])
def test_first_match_that_is_not_expensive(amount: str | None, packs: int) -> None:
    line = choose(SHAMPOOS, _wish("shampoo", amount))
    assert _result(line) == ("Good shampoo, 340 ml", packs)


def test_only_products_in_stock_count_for_the_middle_price() -> None:
    sold_out = [replace(p, available=0) for p in SHAMPOOS[1:3]]
    line = choose([SHAMPOOS[0], *sold_out, SHAMPOOS[3]], _wish("shampoo"))
    assert _result(line) == ("Other shampoo, 180 ml", 1)


def test_expensive_product_of_a_preferred_brand() -> None:
    products = [
        *SHAMPOOS,
        _product("Dove Gold", "1 ltr", 900),
        _product("Dove Daily", "1 ltr", 400),
    ]
    line = choose(products, _wish("shampoo", None, 1, ("Dove",)))
    assert _result(line) == ("Dove Daily, 1 ltr", 1)  # the middle price of this brand counts
    line = choose(products, _wish("shampoo", None, 1, ("Luxury",)))
    assert _result(line) == ("Luxury shampoo, 300 ml", 1)


# --- Pieces ---


def test_pieces_and_weight_are_compared_together() -> None:
    products = [
        _product("Imported Lemon", "2 pcs", 74),
        _product("Bloom Lemon", "4 pcs", 35),
        _product("Lemon", "200 g", 40),
    ]
    assert _result(choose(products, _wish("lemon", "2 piece"))) == ("Bloom Lemon, 4 pcs", 1)
    products[2] = _product("Lemon", "200 g", 20)
    assert _result(choose(products, _wish("lemon", "2 piece"))) == ("Lemon, 200 g", 1)


def test_much_more_than_asked_is_not_better() -> None:
    products = [_product("Few", "6 pcs", 60), _product("Many", "30 pcs", 50)]
    assert _result(choose(products, _wish("egg", "6 piece"))) == ("Few, 6 pcs", 1)
    assert _result(choose(products[1:], _wish("egg", "6 piece"))) == ("Many, 30 pcs", 1)


@pytest.mark.parametrize(
    ("pack_size", "packs"),
    [
        ("25 bags", 2),
        ("50 tea bags", 1),
        ("1 dozen", 5),
        ("100 g", None),  # 50 packs of tea are a mistake
        ("2 rolls", None),
        ("25 things", None),
        ("", None),
    ],
)
def test_fifty_tea_bags(pack_size: str, packs: int | None) -> None:
    line = choose([_product("Tea", pack_size, 100, 99)], _wish("tea bags", "50 piece"))
    assert (line and line.packs) == packs


@pytest.mark.parametrize("pack_size", ["25 things", "", "1 pack"])
def test_pieces_need_a_clear_pack_size(pack_size: str) -> None:
    products = [_product("Soap", pack_size, 30)]
    assert choose(products, _wish("soap", "2 piece")) is None
    assert choose(products, _wish("soap", "2 pack")).packs == 2


def test_many_packs_only_if_someone_asked_for_packs() -> None:
    products = [_product("Small", "100 g", 10, available=99)]
    assert choose(products, _wish("flakes", "2 kg")).packs == MAX_PACKS
    assert choose(products, _wish("flakes", "2.1 kg")) is None
    assert choose(products, _wish("flakes", "30 pack")).packs == 30


@pytest.mark.parametrize(
    ("amount", "pack_size", "available", "problem"),
    [
        ("1 kg", "500 g", 1, Problem.NOT_ENOUGH_STOCK),
        (None, "500 g", 0, Problem.NOT_ENOUGH_STOCK),
        ("3 pack", "500 g", 2, Problem.NOT_ENOUGH_STOCK),
        ("1 kg", "500 ml", 1, Problem.NOT_FOUND),
        ("5 kg", "100 g", 1, Problem.TOO_LARGE),  # too many packs in any case
        ("5 kg", "100 g", 99, Problem.TOO_LARGE),
        ("30 piece", "100 g", 99, Problem.TOO_LARGE),
        ("30 pack", "100 g", 1, Problem.NOT_ENOUGH_STOCK),
    ],
)
def test_why_nothing_was_chosen(
    amount: str | None, pack_size: str, available: int, problem: Problem
) -> None:
    products = [_product("Flakes", pack_size, 10, available)]
    wish = _wish("flakes", amount)
    assert choose(products, wish) is None
    assert find_problem(products, wish) == problem


@pytest.mark.parametrize(
    ("name", "pack_size", "packs", "people", "days"),
    [
        ("jam", "500 g", 1, 4, 14),  # not in the table
        ("spinach", "250 g", 1, 4, 5),  # spoils soon
        ("atta", "5 kg", 1, 10**6, 1),
        ("atta", "50 kg", 9, 1, 60),
        ("atta", "one bag", 1, 4, 14),  # a size that cannot be read
    ],
)
def test_how_long_a_purchase_lasts(
    name: str, pack_size: str, packs: int, people: int, days: int
) -> None:
    assert days_it_lasts(normalize_item_name(name), pack_size, packs, people) == days


def test_more_people_need_more() -> None:
    assert days_it_lasts("rice", "5 kg", 1, 4) < days_it_lasts("rice", "5 kg", 1, 2)
    assert days_it_lasts("rice", "5 kg", 2, 4) > days_it_lasts("rice", "5 kg", 1, 4)
