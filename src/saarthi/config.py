"""Application settings loaded from environment variables or .env."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    # Sarvam AI
    sarvam_api_key: str = ""
    sarvam_llm_model: str = "sarvam-105b"
    sarvam_voice_llm_model: str = "sarvam-105b-conversations"
    sarvam_asr_model: str = "saaras:v4"
    sarvam_tts_model: str = "bulbul:v4-flash"

    # Samvaad & Indus Cowork
    sarvam_samvaad_base_url: str = "https://apps.sarvam.ai/api"
    sarvam_cook_agent_id: str = ""
    sarvam_confirm_agent_id: str = ""
    indus_cowork_base_url: str = "https://apps.sarvam.ai/api/cowork"

    # Telegram
    telegram_bot_token: str = ""

    # Quick-Commerce MCPs
    swiggy_instamart_mcp_url: str = "https://mcp.swiggy.com/im"
    swiggy_instamart_mcp_token: str = ""
    zepto_mcp_url: str = ""
    zepto_mcp_token: str = ""
    use_mock_mcp: bool = True

    # Database & HTTP Server
    database_url: str = "sqlite+aiosqlite:///./saarthi.db"
    api_host: str = "0.0.0.0"
    api_port: int = 8000
    public_base_url: str = "http://localhost:8000"


@lru_cache(maxsize=1)
def get_settings() -> Settings:
    """Return cached application settings."""
    return Settings()
