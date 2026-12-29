"""Guards against leaking model chain-of-thought or internal prompt/tool names to Telegram."""

import re

_THINK_BLOCK = re.compile(r"<(?:think|thought)>.*?</(?:think|thought)>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK = re.compile(r"</?(?:think|thought)\b", re.IGNORECASE)
_INTERNAL_NAMES = re.compile(
    r"\b(?:add_items|remove_item|mark_item|answer_recent_check"
    r"|do_not_buy|not_said|amount_words|owner_words|found_it|still_needed)\b",
    re.IGNORECASE,
)
_META_REASONING = re.compile(
    r"(?:\bthe sender (?:has|is|named|asked|said|wants|mentioned|wrote)\b"
    r"|\bthe instructions say\b"
    r"|\baccording to the (?:rules|instructions)\b"
    r"|\bsystem prompt\b"
    r"|\blet me (?:parse|check|add|call|think|see)\b"
    r"|\bi should (?:add|call|use|ignore|reply)\b"
    r"|\bi will call\b"
    r"|\bthis is a request about\b"
    r"|\bnot a question\b"
    r"|\btool call\b"
    r"|\blist now:\s*"
    r"|\bopen questions:\s*)",
    re.IGNORECASE,
)


def strip_thinking(text: str) -> str:
    """Remove closed <think>...</think> and <thought>...</thought> blocks."""
    return _THINK_BLOCK.sub("", text).strip()


def looks_like_reasoning(text: str) -> bool:
    """Return True if text looks like leaked chain-of-thought or prompt reflection."""
    if not text:
        return False
    if _UNCLOSED_THINK.search(strip_thinking(text)):
        return True
    cleaned = strip_thinking(text)
    return bool(_INTERNAL_NAMES.search(cleaned) or _META_REASONING.search(cleaned))
