"""High-signal Telegram card formatters for inventory checks, carts, and savings."""

from saarthi.db.models import InventoryItem
from saarthi.domain.schemas import DuplicateCheckResult, OptimizedCart

_PLATFORM_LABELS: dict[str, str] = {
    "swiggy_instamart": "Swiggy Instamart",
    "zepto": "Zepto",
}


def format_cook_checkin_card(cook_name: str, result: DuplicateCheckResult) -> str:
    """Format a compact Telegram recap after a cook inventory check-in."""
    lines = [f"Kitchen Check-In Complete ({cook_name})"]
    if result.duplicate_hits:
        skipped = ", ".join(
            f"{hit.inventory_display_name} ({hit.days_since_purchase}d ago)"
            for hit in result.duplicate_hits
        )
        lines.append(f"- Skipped (already in stock): {skipped}")
    if result.needed_items:
        needed = ", ".join(item.name for item in result.needed_items)
        lines.append(f"- Needed: {needed}")
    else:
        lines.append("- Everything requested is already stocked. No order needed!")
    return "\n".join(lines)


def format_cart_confirmation_card(
    cart: OptimizedCart,
    dup_result: DuplicateCheckResult,
    flatmate_count: int,
    order_id: int,
) -> str:
    """Format a concise, single-screen cart confirmation card for the flat Telegram group."""
    platform = _PLATFORM_LABELS.get(cart.winning_platform, cart.winning_platform)
    total_saved = cart.savings.total_savings_inr
    lines = [
        f"{platform} Cart — ₹{cart.final_total_inr:g} (Saved ₹{total_saved:g} total)",
        f"Scaled for {flatmate_count} flatmate(s) · Order #{order_id}",
    ]

    if dup_result.duplicate_hits:
        dup_names = ", ".join(hit.inventory_display_name for hit in dup_result.duplicate_hits)
        lines.append(
            f"- Skipped (recently bought): {dup_names} "
            f"(saved ₹{dup_result.total_duplicate_savings_inr:g})"
        )

    item_summary = ", ".join(f"{sku.title} ({sku.pack_size} ×{sku.quantity})" for sku in cart.items)
    lines.append(f"- Items: {item_summary}")

    if cart.filler is not None:
        lines.append(
            f"- + {cart.filler.display_name} ₹{cart.filler.item_price_inr:g} "
            f"(non-perishable filler — waived ₹{cart.filler.fees_waived_inr:g} fee)"
        )
    elif cart.fees_inr > 0:
        lines.append(f"- Delivery & handling fees: ₹{cart.fees_inr:g}")

    if cart.runner_up_platform and cart.runner_up_total_inr is not None:
        runner = _PLATFORM_LABELS.get(cart.runner_up_platform, cart.runner_up_platform)
        lines.append(f"- Compared against {runner}: ₹{cart.runner_up_total_inr:g}")

    if cart.coupon_code and cart.coupon_discount_inr > 0:
        lines.append(f"- Coupon {cart.coupon_code} applied: -₹{cart.coupon_discount_inr:g}")

    return "\n".join(lines)


def format_inventory_card(items: list[InventoryItem]) -> str:
    """Format the flat's current Household Inventory Ledger."""
    if not items:
        return "Household Inventory is empty. Use /order <items> or send a voice note to start."
    lines = ["Current Household Inventory:"]
    for item in items[:20]:
        date_str = item.last_purchased_at.strftime("%d %b")
        lines.append(
            f"- {item.display_name} ({item.quantity:g} {item.unit}) — bought {date_str} "
            f"by {item.ordered_by}"
        )
    return "\n".join(lines)


def format_savings_card(household_name: str, summary: dict[str, float]) -> str:
    """Format the weekly three-bucket Savings Ledger summary."""
    return (
        f"Weekly Saarthi Recap — {household_name}\n"
        f"- Duplicate orders prevented: ₹{summary.get('duplicate_prevented', 0.0):g}\n"
        f"- Zepto vs. Swiggy Instamart wins: ₹{summary.get('platform_coupon', 0.0):g}\n"
        f"- Delivery & handling fees avoided: ₹{summary.get('fee_avoided', 0.0):g}\n"
        f"- Total saved this week: ₹{summary.get('total', 0.0):g}"
    )
