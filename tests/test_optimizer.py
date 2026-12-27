"""Unit tests for dual-MCP cart comparison and non-perishable fee-avoidance filler."""

from saarthi.domain.optimizer import optimize_cart
from saarthi.domain.schemas import NonPerishableCandidate, PlatformCartQuote, SKUQuote


def _make_quote(
    platform: str,
    subtotal: float,
    delivery_fee: float = 0.0,
    handling_fee: float = 0.0,
    threshold: float | None = 450.0,
    coupon_discount: float = 0.0,
) -> PlatformCartQuote:
    return PlatformCartQuote(
        platform=platform,
        items=[
            SKUQuote(
                requested_name="atta",
                sku_id=f"{platform}-1",
                title="Aashirvaad Atta",
                pack_size="5 kg",
                quantity=1,
                unit_price_inr=subtotal,
                total_price_inr=subtotal,
            )
        ],
        subtotal_inr=subtotal,
        delivery_fee_inr=delivery_fee,
        handling_fee_inr=handling_fee,
        coupon_discount_inr=coupon_discount,
        free_delivery_threshold_inr=threshold,
    )


def test_selects_cheaper_platform_and_adds_non_perishable_filler_to_waive_fee() -> None:
    instamart = _make_quote(
        platform="swiggy_instamart",
        subtotal=405.0,
        delivery_fee=25.0,
        handling_fee=10.0,
        threshold=450.0,
    )
    zepto = _make_quote(
        platform="zepto",
        subtotal=465.0,
        delivery_fee=25.0,
        handling_fee=10.0,
        threshold=499.0,
    )
    staples = [
        NonPerishableCandidate(
            canonical_name="salt", display_name="Tata Salt (1 kg)", price_inr=28.0
        ),
        NonPerishableCandidate(
            canonical_name="poha", display_name="Thick Poha (500 g)", price_inr=48.0
        ),
        NonPerishableCandidate(
            canonical_name="dishwash gel", display_name="Vim Dishwash Gel", price_inr=65.0
        ),
    ]

    # Poha is already stocked recently, so skip poha and pick dishwash gel (₹65 >= ₹45 gap).
    optimized = optimize_cart(
        quotes=[instamart, zepto],
        non_perishable_staples=staples,
        recent_inventory_names={"poha"},
        duplicate_savings_inr=300.0,
    )

    assert optimized.winning_platform == "swiggy_instamart"
    assert optimized.runner_up_platform == "zepto"
    assert optimized.filler is not None
    assert optimized.filler.canonical_name == "dishwash gel"
    assert optimized.filler.fees_waived_inr == 35.0
    assert optimized.fees_inr == 0.0
    assert optimized.final_total_inr == 470.0  # 405 + 65, ₹35 fee waived
    assert optimized.savings.platform_coupon_savings_inr == 60.0
    assert optimized.savings.fee_avoided_savings_inr == 35.0
    assert optimized.savings.duplicate_prevented_savings_inr == 300.0
    assert optimized.savings.total_savings_inr == 395.0


def test_no_filler_added_when_fees_are_zero() -> None:
    instamart = _make_quote(
        platform="swiggy_instamart",
        subtotal=520.0,
        delivery_fee=0.0,
        handling_fee=0.0,
        threshold=450.0,
    )
    zepto = _make_quote(
        platform="zepto",
        subtotal=560.0,
        delivery_fee=0.0,
        handling_fee=0.0,
        threshold=499.0,
    )
    staples = [
        NonPerishableCandidate(
            canonical_name="dishwash gel", display_name="Vim Dishwash Gel", price_inr=65.0
        )
    ]

    optimized = optimize_cart(quotes=[instamart, zepto], non_perishable_staples=staples)

    assert optimized.winning_platform == "swiggy_instamart"
    assert optimized.filler is None
    assert optimized.final_total_inr == 520.0
    assert optimized.savings.fee_avoided_savings_inr == 0.0
