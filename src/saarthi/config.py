"""Application settings loaded from environment variables or .env."""

from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Sarvam AI
    sarvam_api_key: str = Field(default="", repr=False)
    sarvam_llm_model: str = "sarvam-105b"
    sarvam_asr_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v4-flash"

    # Telegram
    telegram_bot_token: str = Field(default="", repr=False)

    # The shop, and the key that encrypts the flatmates' shop logins in the database.
    shop: Literal["practice", "zepto"] = "practice"
    shop_login_key: str = Field(default="", repr=False)
    zepto_redirect_uri: str = "http://localhost:8787/callback"
    # Without this, a real shop only fills a cart and shows its total. The practice shop still
    # orders.
    real_orders: bool = False

    # Swiggy Instamart MCP (queried alongside Zepto; falls back to Zepto on error/timeout)
    swiggy_mcp_enabled: bool = True
    swiggy_mcp_url: str = "https://mcp.swiggy.com/im"
    swiggy_mcp_token: str = Field(default="", repr=False)
    swiggy_timeout_seconds: float = 10.0

    # Database & HTTP Server
    database_url: str = "sqlite+aiosqlite:///./saarthi.db"
    api_host: str = "127.0.0.1"
    api_port: int = 8000


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
