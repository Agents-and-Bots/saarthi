"""Tests for multi-turn conversation memory, lifecycle clearing, and Sarvam-105B CoT guards."""

from decimal import Decimal
from typing import Any

from langchain_core.messages import AIMessage, HumanMessage

from saarthi.agent.guards import looks_like_reasoning, strip_thinking
from saarthi.agent.wording import put_in_words
from saarthi.bot.requests import NOT_ANSWERED_NOW, NOT_READ
from saarthi.db.cart_repository import CartRepository
from saarthi.db.conversation_repository import GROUP_SCOPE, ConversationRepository
from saarthi.db.database import get_session_factory
from saarthi.db.models import CartItem, ConversationTurn
from tests.conftest import Clock
from tests.fake_sarvam import add
from tests.fake_telegram import AMAN, BELA, DEV, DIDI, GROUP, SUNITA, FakeTelegram
from tests.helpers import ExampleShop, ask_for, change_cook, item_states, rows

LEAKED_COT = (
    "The sender has named items but also said 'no follow ups'. However, the instructions say to "
    "use add_items when items are named. The 'please order no follow ups' is a request about "
    "ordering, not a question. I should add the items. Let me parse the message."
)


def _item(name: str, **extra: Any) -> dict[str, Any]:
    base = {
        "name": name,
        "wish": "buy",
        "quantity": "null",
        "unit": "null",
        "amount_words": "null",
        "ownership": "not_said",
        "owner": "null",
        "owner_words": "null",
    }
    return base | extra


async def test_multiturn_followup_resolves_items_amount_and_owner(home: FakeTelegram) -> None:
    """Exact live-screenshot flow: Turn 1 names items, bot clarifies, Turn 2 confirms 'for me'."""
    follow_up = "Should I add detol handwash refill and nivia body lotion 500 ml to the list?"
    home.sarvam.will([("reply", {"text": follow_up})], [("reply", {"text": follow_up})])
    await home.ask(DEV, "detol handwash refill, nivia body lotion aloe hydration 500 ml")
    assert follow_up in home.last_text

    # Turn 2: Dev confirms "yeah please order this for me" without repeating the product names.
    home.sarvam.will(
        [
            (
                "add_items",
                {
                    "items": [
                        _item(
                            "detol handwash refill",
                            ownership="personal",
                            owner="Dev",
                            owner_words="for me",
                        ),
                        _item(
                            "nivia body lotion aloe hydration",
                            quantity="500",
                            unit="ml",
                            amount_words="500 ml",
                            ownership="personal",
                            owner="Dev",
                            owner_words="for me",
                        ),
                    ]
                },
            )
        ]
    )
    await home.write(DEV, "yeah please order this for me")

    # Verify the model received Turn 1 (HumanMessage) + Bot follow-up (AIMessage) + Turn 2.
    last_prompt = home.sarvam.model.seen[-1]
    assert any(
        isinstance(m, HumanMessage) and "nivia body lotion aloe hydration 500 ml" in str(m.content)
        for m in last_prompt[:-1]
    )
    assert any(isinstance(m, AIMessage) and follow_up in str(m.content) for m in last_prompt)

    items = await rows(CartItem)
    by_name = {i.name: i for i in items}
    assert set(by_name) == {"detol handwash refill", "nivia body lotion aloe hydration"}
    assert by_name["detol handwash refill"].owner.name == "Dev"
    assert by_name["detol handwash refill"].quantity is None
    assert by_name["nivia body lotion aloe hydration"].owner.name == "Dev"
    assert by_name["nivia body lotion aloe hydration"].quantity == Decimal("500")
    assert by_name["nivia body lotion aloe hydration"].unit == "ml"


async def test_addressed_bare_list_includes_direct_address_hint(home: FakeTelegram) -> None:
    home.sarvam.will(
        [
            (
                "add_items",
                {
                    "items": [
                        _item("detol handwash refill"),
                        _item(
                            "nivia body lotion aloe hydration",
                            quantity="500",
                            unit="ml",
                            amount_words="500 ml",
                        ),
                    ]
                },
            )
        ]
    )
    await home.ask(DEV, "detol handwash refill, nivia body lotion aloe hydration 500 ml")
    system_text = home.sarvam.model.seen[-1][0].content
    assert "The sender directly addressed Saarthi." in system_text
    assert len(await rows(CartItem)) == 2


async def test_graph_round_counter_ignores_historical_ai_messages(home: FakeTelegram) -> None:
    """Even with >= 3 prior AIMessages in history, a new turn still gets its full MAX_ROUNDS."""
    async with get_session_factory().begin() as session:
        convs = ConversationRepository(session)
        for idx in range(4):
            await convs.add_turn(1, GROUP_SCOPE, "user", f"msg {idx}", sender_name="Dev")
            await convs.add_turn(1, GROUP_SCOPE, "assistant", f"reply {idx}")

    # Round 1 returns an invalid call (empty items) -> must trigger correction, NOT stop as last!
    home.sarvam.will([("add_items", {"items": []})], [add("milk")])
    await home.write(DEV, "add milk")
    assert await item_states() == [("milk", "clear", "unknown")]


async def test_conversation_clears_on_order_claim_cancel_empty_and_expiry(
    home: FakeTelegram, example_shop: ExampleShop, time: Clock
) -> None:
    # 1. Order claim/confirmation clears conversation turns.
    await ask_for(home, AMAN, "atta", ownership="common", owner="null", owner_words="for all")
    assert len(await rows(ConversationTurn)) >= 2
    await home.tap_label(AMAN, "Place order")
    assert await rows(ConversationTurn) == []

    # 2. Cart cancellation clears conversation turns.
    await ask_for(home, AMAN, "salt", ownership="common", owner="null", owner_words="for all")
    assert len(await rows(ConversationTurn)) >= 2
    await home.tap_label(AMAN, "Cancel")
    assert await rows(ConversationTurn) == []

    # 3. Emptying the list clears conversation turns.
    await ask_for(home, AMAN, "tea", ownership="common", owner="null", owner_words="for all")
    assert len(await rows(ConversationTurn)) >= 2
    not_said = {"ownership": "not_said", "owner": "null", "owner_words": "null"}
    home.sarvam.will([("remove_item", {"name": "tea"} | not_said)])
    await home.write(AMAN, "remove tea")
    assert await rows(ConversationTurn) == []

    # 4. 24h cart expiry clears conversation turns.
    await ask_for(home, AMAN, "poha", ownership="common", owner="null", owner_words="for all")
    assert len(await rows(ConversationTurn)) >= 2
    time.forward(hours=25)
    async with get_session_factory().begin() as session:
        await CartRepository(session).find_open_cart(1)
    assert await rows(ConversationTurn) == []


async def test_group_and_cook_histories_are_strictly_isolated(home: FakeTelegram) -> None:
    await ask_for(home, DEV, "bread", ownership="personal", owner="me", owner_words="mine")
    await ask_for(home, DIDI, "atta")

    # Cook's next prompt never sees Dev's group turns ("bread").
    await home.write(DIDI, "what did I ask for?")
    cook_prompt = "\n".join(str(m.content) for m in home.sarvam.model.seen[-1][1:])
    assert "bread" not in cook_prompt
    assert "atta" in cook_prompt

    # Group's next prompt never sees Didi's private turns.
    home.sarvam.will([("ignore", {})])
    await home.ask(DEV, "hello")
    group_prompt = "\n".join(str(m.content) for m in home.sarvam.model.seen[-1][1:])
    assert "what did I ask for?" not in group_prompt

    # Replacing the cook purges the old cook's private history.
    await change_cook(home, SUNITA)
    await home.write(SUNITA, "namaste")
    sunita_prompt = "\n".join(str(m.content) for m in home.sarvam.model.seen[-1][1:])
    assert "what did I ask for?" not in sunita_prompt


async def test_cross_flatmate_ownership_forgery_is_blocked(home: FakeTelegram) -> None:
    """Flatmate A's historical 'for me' cannot be used to forge ownership on Flatmate B's turn."""
    await ask_for(home, DEV, "milk", ownership="personal", owner="me", owner_words="for me")

    # Bela writes "bread" without saying who it is for; model tries to quote Dev's "for me".
    home.sarvam.will(
        [
            (
                "add_items",
                {
                    "items": [
                        _item("bread", ownership="personal", owner="Dev", owner_words="for me")
                    ]
                },
            )
        ]
    )
    await home.write(BELA, "bread")
    bread = next(i for i in await rows(CartItem) if i.name == "bread")
    assert bread.ownership == "unknown"
    assert bread.owner_member_id is None


async def test_cot_in_reply_is_blocked_and_never_resurrected_by_ignore(home: FakeTelegram) -> None:
    # Case 1: Round 1 leaks CoT in reply(), Round 2 recovers with add_items -> items added, no CoT.
    home.sarvam.will([("reply", {"text": LEAKED_COT})], [add("detol handwash refill")])
    count = len(home.sent)
    await home.ask(DEV, "detol handwash refill please order no follow ups")
    sent = "\n".join(home.texts_since(count))
    assert "Let me parse" not in sent
    assert "add_items" not in sent
    assert any(i.name == "detol handwash refill" for i in await rows(CartItem))

    # Case 2: Round 1 leaks CoT in reply(), Round 2 calls ignore() -> CoT is NOT resurrected!
    home.sarvam.will([("reply", {"text": LEAKED_COT})], [("ignore", {})])
    home.sarvam.model.answer = "On the list: detol handwash refill."
    count = len(home.sent)
    await home.ask(DEV, "just checking")
    sent = "\n".join(home.texts_since(count))
    assert "Let me parse" not in sent
    assert "The sender has named items" not in sent

    # Case 3: CoT persists through final round -> NOT_READ, never sent or saved to memory.
    home.sarvam.will(
        [("reply", {"text": LEAKED_COT})],
        [("reply", {"text": LEAKED_COT})],
        [("reply", {"text": LEAKED_COT})],
    )
    count = len(home.sent)
    await home.ask(DEV, "one more thing")
    assert home.texts_since(count) == [NOT_READ]
    assert not any("Let me parse" in t.content for t in await rows(ConversationTurn))


async def test_cot_dropped_when_paired_with_add_items(home: FakeTelegram) -> None:
    home.sarvam.will([("reply", {"text": LEAKED_COT}), add("soap")])
    count = len(home.sent)
    await home.write(DEV, "soap")
    sent = "\n".join(home.texts_since(count))
    assert "Let me parse" not in sent
    assert any(i.name == "soap" for i in await rows(CartItem))


async def test_cot_blocked_in_write_answer_and_put_in_words(home: FakeTelegram) -> None:
    # write_answer rejects CoT -> NOT_ANSWERED_NOW
    home.sarvam.model.answer = LEAKED_COT
    await home.ask(DEV, "what is on the list?")
    assert home.last_text == NOT_ANSWERED_NOW

    # put_in_words falls back to English when translation contains CoT or <think>
    class _LeakyModel:
        def bind(self, **_kwargs: Any) -> "_LeakyModel":
            return self

        async def ainvoke(self, _messages: Any) -> AIMessage:
            return AIMessage("<think>let me translate</think> The sender asked for milk.")

    translated = await put_in_words(_LeakyModel(), "I have noted: milk.", "hi-IN")
    assert translated == "I have noted: milk."

    assert strip_thinking("<think>secret</think>Hello") == "Hello"
    assert looks_like_reasoning("<think>unclosed") is True
    assert looks_like_reasoning(LEAKED_COT) is True
    assert looks_like_reasoning("Which milk do you want?") is False


async def test_qa_receives_history_without_duplicating_current_question(home: FakeTelegram) -> None:
    home.sarvam.model.answer = "Yes, milk is on the list."
    await ask_for(home, DEV, "milk")
    await home.ask(DEV, "is milk on the list?", GROUP)
    question_messages = home.sarvam.model.questions[-1]
    user_contents = [str(m.content) for m in question_messages if isinstance(m, HumanMessage)]
    assert sum("is milk on the list?" in c for c in user_contents) == 1
    assert any("milk" in c for c in user_contents[:-1])
