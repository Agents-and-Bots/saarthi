"""Dual-MCP cart comparison and non-perishable fee-avoidance cart filler."""

from saarthi.domain.inventory import normalize_item_name
from saarthi.domain.schemas import (
    FillerOption,
    NonPerishableCandidate,
    OptimizedCart,
    PlatformCartQuote,
    SavingsBreakdown,
)


def _select_fee_avoidance_filler(
    quote: PlatformCartQuote,
    candidates: list[NonPerishableCandidate],
    recent_inventory_names: set[str],
) -> FillerOption | None:
    """Pick the smallest useful non-perishable staple that waives avoidable delivery/handling fees.

    A filler is only suggested when:
    - The cart currently incurs avoidable fees (delivery + small-cart + handling > 0),
    - There is a free-delivery/fee-waiver threshold above the current subtotal, and
    - A non-perishable staple not recently stocked clears the gap with net positive value.
    """
    avoidable_fees = quote.total_fees_inr
    threshold = quote.free_delivery_threshold_inr
    if avoidable_fees <= 0 or threshold is None:
        return None

    gap = round(threshold - quote.subtotal_inr, 2)
    if gap <= 0:
        return None

    eligible = [
        c
        for c in candidates
        if normalize_item_name(c.canonical_name) not in recent_inventory_names
        and c.price_inr >= gap
    ]
    if not eligible:
        return None

    # Prefer the lowest-priced staple that clears the threshold so we don't inflate the bill.
    chosen = min(eligible, key=lambda c: c.price_inr)
    net_extra = round(chosen.price_inr - avoidable_fees, 2)
    return FillerOption(
        canonical_name=chosen.canonical_name,
        display_name=chosen.display_name,
        item_price_inr=round(chosen.price_inr, 2),
        fees_waived_inr=round(avoidable_fees, 2),
        net_extra_spend_inr=net_extra,
        reason=(
            f"Adding {chosen.display_name} (₹{chosen.price_inr:g}) waives "
            f"₹{avoidable_fees:g} in delivery/handling fees "
            f"(effective extra spend: ₹{max(0.0, net_extra):g})."
        ),
    )


def optimize_cart(
    quotes: list[PlatformCartQuote],
    non_perishable_staples: list[NonPerishableCandidate] | None = None,
    recent_inventory_names: set[str] | None = None,
    duplicate_savings_inr: float = 0.0,
) -> OptimizedCart:
    """Compare quick-commerce MCP quotes and apply non-perishable fee avoidance if beneficial."""
    if not quotes:
        raise ValueError("At least one PlatformCartQuote is required to optimize a cart.")

    ranked = sorted(quotes, key=lambda q: q.payable_total_inr)
    winner = ranked[0]
    runner_up = ranked[1] if len(ranked) > 1 else None

    platform_savings = (
        round(runner_up.payable_total_inr - winner.payable_total_inr, 2)
        if runner_up is not None
        else 0.0
    )

    recent_norm = {normalize_item_name(n) for n in (recent_inventory_names or set())}
    filler = _select_fee_avoidance_filler(
        quote=winner,
        candidates=non_perishable_staples or [],
        recent_inventory_names=recent_norm,
    )

    if filler is not None:
        final_subtotal = round(winner.subtotal_inr + filler.item_price_inr, 2)
        final_fees = 0.0
        final_total = round(max(0.0, final_subtotal - winner.coupon_discount_inr), 2)
        fee_avoided = filler.fees_waived_inr
    else:
        final_subtotal = round(winner.subtotal_inr, 2)
        final_fees = winner.total_fees_inr
        final_total = winner.payable_total_inr
        fee_avoided = 0.0

    savings = SavingsBreakdown(
        platform_coupon_savings_inr=round(platform_savings + winner.coupon_discount_inr, 2),
        duplicate_prevented_savings_inr=round(duplicate_savings_inr, 2),
        fee_avoided_savings_inr=round(fee_avoided, 2),
    )

    return OptimizedCart(
        winning_platform=winner.platform,
        runner_up_platform=runner_up.platform if runner_up else None,
        runner_up_total_inr=runner_up.payable_total_inr if runner_up else None,
        items=winner.items,
        filler=filler,
        subtotal_inr=final_subtotal,
        fees_inr=final_fees,
        coupon_code=winner.coupon_code,
        coupon_discount_inr=winner.coupon_discount_inr,
        final_total_inr=final_total,
        savings=savings,
    )
