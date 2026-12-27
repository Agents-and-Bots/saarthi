"""Async wrapper around the official Sarvam AI Python SDK (sarvamai)."""

import io
import json
import re
from typing import Any

from sarvamai import AsyncSarvamAI

from saarthi.config import Settings, get_settings
from saarthi.domain.schemas import RequestedItem

DEFAULT_GROCERY_KEYTERMS: list[str] = [
    "Aashirvaad",
    "Fortune",
    "Amul",
    "Tata Salt",
    "Tata Sampann",
    "Vim",
    "Surf Excel",
    "sarson ka tel",
    "atta",
    "toor dal",
    "poha",
    "tamatar",
    "doodh",
    "paneer",
    "Zepto",
    "Instamart",
]


class SarvamClient:
    """Thin async client for Saaras v4 (ASR), Sarvam-105B (LLM), and Bulbul v4 Flash (TTS)."""

    def __init__(self, settings: Settings | None = None) -> None:
        self.settings = settings or get_settings()
        self._client: AsyncSarvamAI | None = None

    @property
    def is_configured(self) -> bool:
        key = self.settings.sarvam_api_key.strip()
        return bool(key and key != "your_sarvam_api_key_here")

    def _get_client(self) -> AsyncSarvamAI:
        if not self.is_configured:
            raise RuntimeError("SARVAM_API_KEY is not configured in the environment.")
        if self._client is None:
            self._client = AsyncSarvamAI(api_subscription_key=self.settings.sarvam_api_key)
        return self._client

    async def transcribe_audio(
        self,
        audio_bytes: bytes,
        filename: str = "voice.ogg",
        mode: str = "codemix",
        language_code: str | None = None,
        keyterms: list[str] | None = None,
    ) -> dict[str, Any]:
        """Transcribe multilingual audio via Saaras v4 with optional keyterm prompting."""
        client = self._get_client()
        buffer = io.BytesIO(audio_bytes)
        buffer.name = filename

        kwargs: dict[str, Any] = {
            "file": buffer,
            "model": self.settings.sarvam_asr_model,
            "mode": mode,
        }
        if language_code:
            kwargs["language_code"] = language_code
        terms = (keyterms or DEFAULT_GROCERY_KEYTERMS)[:50]
        if terms:
            kwargs["keyterms"] = terms

        response = await client.speech_to_text.transcribe(**kwargs)
        transcript = getattr(response, "transcript", str(response))
        detected_lang = getattr(response, "language_code", language_code or "en-IN")
        return {"transcript": transcript, "language_code": detected_lang}

    async def synthesize_speech(
        self,
        text: str,
        language_code: str = "hi-IN",
        speaker: str = "kavya_hi_conversational",
    ) -> Any:
        """Synthesize natural Indian speech via Bulbul v4 Flash."""
        client = self._get_client()
        return await client.text_to_speech.convert(
            text=text,
            language_code=language_code,
            model=self.settings.sarvam_tts_model,
            speaker=speaker,
        )

    async def parse_grocery_request(
        self,
        text: str,
        household_size: int = 3,
        known_items: list[str] | None = None,
    ) -> list[RequestedItem]:
        """Extract structured grocery refill items from multilingual text using Sarvam-105B.

        Falls back to a lightweight local parser when SARVAM_API_KEY is unset (local dev/tests).
        """
        if not self.is_configured:
            return self._fallback_parse_items(text)

        client = self._get_client()
        system_prompt = (
            "You extract grocery items from multilingual Indian household messages "
            "(English, Hindi, Hinglish, Marathi, Tamil, Telugu, Bengali, Kannada, etc.). "
            f"Scale implicit pack quantities sensibly for {household_size} flatmates. "
            "Return ONLY a JSON array of objects with keys: name, quantity (number), unit, "
            "preferred_brand (string or null)."
        )
        known_hint = (
            f"\nKnown household pantry items: {', '.join(known_items)}" if known_items else ""
        )
        response = await client.chat.completions(
            model=self.settings.sarvam_llm_model,
            messages=[
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": f"Message: {text}{known_hint}"},
            ],
            temperature=0.1,
            max_tokens=512,
        )
        raw = response.choices[0].message.content or "[]"
        match = re.search(r"\[.*\]", raw, flags=re.DOTALL)
        parsed = json.loads(match.group(0)) if match else []
        return [RequestedItem.model_validate(item) for item in parsed]

    async def generate_reply(self, instruction: str, language_hint: str = "en-IN") -> str:
        """Generate a concise, signal-first multilingual reply using Sarvam-105B."""
        if not self.is_configured:
            return instruction

        client = self._get_client()
        response = await client.chat.completions(
            model=self.settings.sarvam_llm_model,
            messages=[
                {
                    "role": "system",
                    "content": (
                        "You are Saarthi, a concise household grocery assistant for Indian flats. "
                        f"Reply naturally in language {language_hint} in under 3 short lines."
                    ),
                },
                {"role": "user", "content": instruction},
            ],
            temperature=0.3,
            max_tokens=200,
        )
        return (response.choices[0].message.content or instruction).strip()

    @staticmethod
    def _fallback_parse_items(text: str) -> list[RequestedItem]:
        """Deterministic fallback parser for local development without a live LLM key."""
        cleaned = re.sub(r"^(add|order|get|mangwa\s*do|lao)\s+", "", text.strip(), flags=re.I)
        parts = re.split(r",|\band\b|\baur\b|\+", cleaned, flags=re.I)
        items: list[RequestedItem] = []
        for part in parts:
            token = part.strip(" .!?")
            if not token:
                continue
            qty_match = re.match(r"^(\d+(?:\.\d+)?)\s*(kg|g|l|ml|pack|packs)?\s+(.+)$", token, re.I)
            if qty_match:
                qty = float(qty_match.group(1))
                unit = (qty_match.group(2) or "pack").lower()
                name = qty_match.group(3).strip()
                items.append(RequestedItem(name=name, quantity=qty, unit=unit))
            else:
                items.append(RequestedItem(name=token, quantity=1.0, unit="pack"))
        return items
