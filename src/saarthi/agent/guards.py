"""Guards that strip or reject model chain-of-thought and prompt-reflection text.

Sarvam-105B occasionally leaks <think>/<thought> tags, internal tool/schema names, or English
meta-reasoning into user-facing text. Every text path from the model passes through here.
"""

import re

_THINK_BLOCK = re.compile(r"<(think|thought)\b[^>]*>.*?</\1>", re.IGNORECASE | re.DOTALL)
_UNCLOSED_THINK = re.compile(r"<(think|thought)\b[^>]*>.*$", re.IGNORECASE | re.DOTALL)
_STRAY_CLOSE_THINK = re.compile(r"</(?:think|thought)>", re.IGNORECASE)

_INTERNAL_NAMES = re.compile(
    r"\b(?:"
    r"add_items|remove_item|mark_item|answer_recent_check|answer_question|"
    r"request_words|amount_words|owner_words|amount_is|do_not_buy|not_said|"
    r"found_it|still_needed|reasoning_effort"
    r")\b",
    re.IGNORECASE,
)

_META_REASONING = re.compile(
    r"(?:"
    r"\bthe sender (?:has|is|wants|asks|asked|says|said|mentioned|did not|didn't)\b|"
    r"\bthe sender's message\b|"
    r"\bthe (?:user|speaker) (?:has|is|wants|asks|asked|says|said|mentioned)\b|"
    r"\b(?:the|my) instructions say\b|"
    r"\b(?:per|according to|following) the instructions\b|"
    r"\bsystem prompt\b|"
    r"\blet me (?:parse|check the instructions|check the rules|analyze|analyse|call)\b|"
    r"\blet's (?:parse|check the instructions|check the rules|call)\b|"
    r"\bi should (?:add|remove|call|use|ignore|mark|reply)\b|"
    r"\bi (?:need|will|must) (?:to )?call\b|"
    r"\bcall (?:ignore|reply|add_items|remove_item|mark_item|"
    r"answer_question|answer_recent_check)\b|"
    r"\bthe newest message (?:says|asks|does not|doesn't|has|is)\b|"
    r"\btool call\b"
    r")",
    re.IGNORECASE,
)


def strip_thinking(text: str) -> str:
    """Remove <think>...</think> and <thought>...</thought> blocks from model output."""
    cleaned = _THINK_BLOCK.sub("", text)
    cleaned = _UNCLOSED_THINK.sub("", cleaned)
    cleaned = _STRAY_CLOSE_THINK.sub("", cleaned)
    return cleaned.strip()


def looks_like_reasoning(text: str) -> bool:
    """Return True if text looks like leaked chain-of-thought or internal prompt/tool reflection."""
    return bool(_INTERNAL_NAMES.search(text) or _META_REASONING.search(text))
