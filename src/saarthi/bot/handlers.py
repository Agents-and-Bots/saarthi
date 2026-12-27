"""Telegram group command, multilingual text, voice note, and callback handlers."""

from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import ContextTypes

from saarthi.bot.cards import (
    format_cart_confirmation_card,
    format_inventory_card,
    format_savings_card,
)
from saarthi.db.database import get_session_factory
from saarthi.db.repository import HouseholdRepository
from saarthi.services.orchestrator import HouseholdOrchestrator


async def start_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Initialize the flat's Telegram group with Saarthi."""
    if not update.effective_chat or not update.message:
        return
    chat_title = update.effective_chat.title or "Shared Flat"
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        await repo.get_or_create_household(update.effective_chat.id, name=chat_title)

    await update.message.reply_text(
        f"Namaste! Saarthi is ready for {chat_title}.\n"
        "1. Every flatmate can run /join [language] [phone] to onboard.\n"
        "2. Register the cook with /cook <name> <phone> [language] [telegram_user_id].\n"
        "3. Cook can call Saarthi or send voice notes here; flatmates can add items anytime "
        "in any language via voice or /order <items>."
    )


async def join_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Onboard a flatmate: /join [language, e.g. hi-IN] [phone]."""
    if not update.effective_chat or not update.effective_user or not update.message:
        return
    user = update.effective_user
    args = context.args or []
    preferred_lang = args[0] if len(args) >= 1 else "en-IN"
    phone = args[1] if len(args) >= 2 else None
    chat_title = update.effective_chat.title or "Shared Flat"

    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await repo.get_or_create_household(update.effective_chat.id, name=chat_title)
        member = await repo.upsert_member(
            household_id=household.id,
            telegram_user_id=user.id,
            name=user.full_name,
            preferred_language=preferred_lang,
            phone=phone,
        )
        total = await repo.count_flatmates(household.id)

    await update.message.reply_text(
        f"Welcome {member.name} ({member.role}, language: {member.preferred_language})! "
        f"Household size is now {total} flatmate(s). Saarthi will call you in "
        f"{member.preferred_language} when final cart confirmation is ready."
    )


async def cook_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Register the cook: /cook <name> <phone> [language] [telegram_user_id]."""
    if not update.effective_chat or not update.message:
        return
    args = context.args or []
    if len(args) < 2:
        await update.message.reply_text(
            "Usage: /cook <name> <phone> [language, e.g. hi-IN] [telegram_user_id]"
        )
        return

    cook_name, cook_phone = args[0], args[1]
    cook_lang = args[2] if len(args) >= 3 else "hi-IN"
    cook_tg_id = int(args[3]) if len(args) >= 4 and args[3].isdigit() else None
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await repo.get_or_create_household(update.effective_chat.id)
        await repo.set_cook(
            household.id,
            cook_name,
            cook_phone,
            cook_lang,
            cook_telegram_user_id=cook_tg_id,
        )

    await update.message.reply_text(
        f"Saved cook {cook_name} ({cook_phone}, language: {cook_lang}). "
        "Whenever they call Saarthi or send a voice message here, Saarthi will check "
        "inventory in their language and call a flatmate once the final cart is ready."
    )


async def inventory_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display the flat's current Household Inventory Ledger."""
    if not update.effective_chat or not update.message:
        return
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await repo.get_or_create_household(update.effective_chat.id)
        items = await repo.get_inventory(household.id)
    await update.message.reply_text(format_inventory_card(items))


async def savings_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Display the flat's 7-day three-bucket Savings Ledger summary."""
    if not update.effective_chat or not update.message:
        return
    async with get_session_factory()() as session:
        repo = HouseholdRepository(session)
        household = await repo.get_or_create_household(update.effective_chat.id)
        summary = await repo.weekly_savings_summary(household.id)
    await update.message.reply_text(format_savings_card(household.name, summary))


async def _process_item_request(
    update: Update,
    raw_text: str,
    from_cook: bool = False,
) -> None:
    if not update.effective_chat or not update.message:
        return
    sender_id = update.effective_user.id if update.effective_user else None

    async with get_session_factory()() as session:
        orch = HouseholdOrchestrator(session)
        household = await orch.repo.get_or_create_household(update.effective_chat.id)
        flatmates = max(1, await orch.repo.count_flatmates(household.id))
        known_names = [i.display_name for i in await orch.repo.get_inventory(household.id)]
        requested = await orch.sarvam.parse_grocery_request(
            raw_text, household_size=flatmates, known_items=known_names
        )
        if not requested:
            await update.message.reply_text(
                "I couldn't spot any grocery items in that message. Try: /order atta, tomatoes"
            )
            return

        target_member_id = None if from_cook else sender_id
        dup_result, optimized, order, call_result = (
            await orch.complete_cook_request_and_call_roommate(
                household_id=household.id,
                requested_items=requested,
                target_member_telegram_id=target_member_id,
            )
        )

        # If the cook sent a voice note in chat, reply directly in the cook's regional language.
        if from_cook and dup_result.duplicate_hits:
            dup_summary = " ".join(hit.message for hit in dup_result.duplicate_hits)
            cook_reply = await orch.sarvam.generate_reply(
                f"Politely tell the cook that these items were already ordered: {dup_summary}",
                language_hint=household.cook_language,
            )
            await update.message.reply_text(cook_reply)

    if optimized is None or order is None:
        skipped = ", ".join(hit.message for hit in dup_result.duplicate_hits)
        await update.message.reply_text(
            f"All requested items were recently bought — no order needed!\n{skipped}"
        )
        return

    card = format_cart_confirmation_card(
        cart=optimized,
        dup_result=dup_result,
        flatmate_count=flatmates,
        order_id=order.id,
    )
    if call_result:
        call_lang = call_result.get("language_code", "en-IN")
        call_status = call_result.get("status", "initiated")
        card += f"\n- Final confirmation call ({call_lang}): {call_status}"

    keyboard = InlineKeyboardMarkup(
        [
            [
                InlineKeyboardButton(
                    f"Confirm & Pay ₹{optimized.final_total_inr:g}",
                    callback_data=f"confirm_order:{order.id}",
                ),
                InlineKeyboardButton("Cancel", callback_data=f"cancel_order:{order.id}"),
            ]
        ]
    )
    await update.message.reply_text(card, reply_markup=keyboard)


async def order_command(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Parse and compare items from `/order <items>` in any language."""
    if not update.message:
        return
    query = " ".join(context.args or []).strip()
    if not query:
        await update.message.reply_text("Usage: /order <items in any language>")
        return
    await _process_item_request(update, query, from_cook=False)


async def voice_note_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Transcribe a cook or flatmate's multilingual Telegram voice note via Saaras v4."""
    if not update.effective_chat or not update.message or not update.message.voice:
        return
    voice_file = await update.message.voice.get_file()
    audio_bytes = bytes(await voice_file.download_as_bytearray())
    sender_id = update.effective_user.id if update.effective_user else None

    async with get_session_factory()() as session:
        orch = HouseholdOrchestrator(session)
        household = await orch.repo.get_or_create_household(update.effective_chat.id)
        from_cook = (
            household.cook_telegram_user_id is not None
            and sender_id == household.cook_telegram_user_id
        )
        if not orch.sarvam.is_configured:
            await update.message.reply_text(
                "SARVAM_API_KEY is not configured yet for Saaras v4 voice transcription."
            )
            return
        stt = await orch.sarvam.transcribe_audio(
            audio_bytes,
            filename="telegram_voice.ogg",
            language_code=household.cook_language if from_cook else None,
        )

    await _process_item_request(update, stt["transcript"], from_cook=from_cook)


async def cart_callback_handler(update: Update, context: ContextTypes.DEFAULT_TYPE) -> None:
    """Handle inline Confirm & Pay / Cancel buttons on Telegram cart cards."""
    query = update.callback_query
    if not query or not query.data:
        return
    await query.answer()

    action, _, raw_id = query.data.partition(":")
    if not raw_id.isdigit():
        return
    order_id = int(raw_id)

    if action == "cancel_order":
        await query.edit_message_text(f"Order #{order_id} cancelled. Nothing was charged.")
        return

    if action == "confirm_order":
        payer = query.from_user.full_name if query.from_user else "Flatmate"
        async with get_session_factory()() as session:
            orch = HouseholdOrchestrator(session)
            order = await orch.finalize_paid_order(order_id=order_id, paid_by=payer)
        await query.edit_message_text(
            f"Order #{order.id} confirmed & paid by {payer} (₹{order.total_inr:g} on "
            f"{order.platform}). Household Inventory and Savings Ledger updated!"
        )
