"""Connections to Sarvam AI: the chat model, speech to text, and text to speech."""

import asyncio
import base64
import io
import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
from langchain_sarvam import ChatSarvam
from sarvamai import AsyncSarvamAI

from saarthi.config import Settings

logger = logging.getLogger(__name__)

CALL_SECONDS = 20
SPEECH_SECONDS = 12
KEY_OR_LIMIT_PROBLEMS = (401, 402, 403, 408, 429)  # HTTP status codes
MAX_KEY_TERMS = 50  # Sarvam's own limits
MAX_KEY_TERM_LENGTH = 64
MAX_SPEECH_LENGTH = 2400
V3_SPEAKER = "kavya"
V4_SPEAKERS: dict[str, str] = {
    "en-IN": "roopa_en_conversational",
    "hi-IN": "kavya_hi_conversational",
    "bn-IN": "roopa_bn_conversational",
    "gu-IN": "pooja_gu_conversational",
    "kn-IN": "chaitra_kn_conversation",
    "mr-IN": "ishita_mr_conversational",
    "pa-IN": "anand_pa_conversation",
    "ta-IN": "gokul_ta_narration",
    "te-IN": "kavitha_te_conversation",
}


def speaker_for(model: str, language: str) -> str | None:
    """Return a speaker compatible with the TTS model and language, or None for model default."""
    if model.startswith("bulbul:v3"):
        return V3_SPEAKER
    if model.startswith("bulbul:v4"):
        return V4_SPEAKERS.get(language)
    return None


class SarvamUnavailable(Exception):
    """Sarvam gave no usable answer."""


class UnusableAnswer(SarvamUnavailable):
    """Sarvam works, but its answer to this message was cut off or unreadable."""


@asynccontextmanager
async def sarvam_call(seconds: float) -> AsyncIterator[None]:
    """Limit the time of a call, and turn every problem into SarvamUnavailable.

    Only the kind of error is logged, because the error text can contain what people wrote.
    """
    try:
        async with asyncio.timeout(seconds):
            yield
    except SarvamUnavailable:
        raise
    except Exception as error:
        cause = error.__cause__ or error
        status = getattr(cause, "status_code", None) or 0
        logger.warning("Sarvam did not answer: %s, status %s", type(error).__name__, status)
        no_connection = isinstance(cause, (TimeoutError, httpx.TransportError))
        if no_connection or status in KEY_OR_LIMIT_PROBLEMS or status >= 500:
            raise SarvamUnavailable from None
        raise UnusableAnswer from None


class SarvamClient:
    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self._client: AsyncSarvamAI | None = None

    @property
    def is_configured(self) -> bool:
        key = self.settings.sarvam_api_key.strip()
        return bool(key and key != "your_sarvam_api_key_here")

    def make_chat_model(self) -> ChatSarvam | None:
        """Return Sarvam-105B for the agent, or None if there is no key."""
        if not self.is_configured:
            return None
        return ChatSarvam(
            model=self.settings.sarvam_llm_model,
            api_key=self.settings.sarvam_api_key.strip(),
            temperature=0,
            max_tokens=2000,
            # ChatSarvam ignores its own max_retries field. These options reach the real request.
            model_kwargs={"request_options": {"timeout_in_seconds": CALL_SECONDS}},
        )

    def _get_client(self) -> AsyncSarvamAI:
        if not self.is_configured:
            raise SarvamUnavailable
        if self._client is None:
            self._client = AsyncSarvamAI(
                api_subscription_key=self.settings.sarvam_api_key.strip(), timeout=CALL_SECONDS
            )
        return self._client

    async def transcribe(self, audio: bytes, key_terms: list[str]) -> str:
        """Turn a voice note into text with Saaras. Sarvam finds the language itself."""
        client = self._get_client()
        file = io.BytesIO(audio)
        file.name = "voice.ogg"
        async with sarvam_call(CALL_SECONDS):
            response = await client.speech_to_text.transcribe(
                file=file,
                model=self.settings.sarvam_asr_model,
                mode="codemix",
                keyterms=[term[:MAX_KEY_TERM_LENGTH] for term in key_terms[:MAX_KEY_TERMS]],
            )
        return (response.transcript or "").strip()

    async def speak(self, text: str, language: str) -> bytes:
        """Turn text into a voice note with Bulbul, in the Opus format that Telegram needs."""
        client = self._get_client()
        kwargs: dict[str, Any] = {
            "text": text[:MAX_SPEECH_LENGTH],
            "language_code": language,
            "model": self.settings.sarvam_tts_model,
            "output_audio_codec": "opus",
            "speech_sample_rate": 24000,
        }
        if speaker := speaker_for(self.settings.sarvam_tts_model, language):
            kwargs["speaker"] = speaker
        async with sarvam_call(SPEECH_SECONDS):
            response = await client.text_to_speech.convert(**kwargs)
            return base64.b64decode(response.audios[0])
