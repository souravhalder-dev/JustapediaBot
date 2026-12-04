"""Configuration management via environment variables."""
from functools import lru_cache
from typing import Optional
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=(".env.local", ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # PostgreSQL (NeonDB)
    database_url: str = ""

    # Justapedia MediaWiki API
    justapedia_api_url: str = "https://justapedia.org/api.php"
    justapedia_bot_username: Optional[str] = None
    justapedia_bot_password: Optional[str] = None

    # Optional external provider API keys
    api_football_key: Optional[str] = None
    cricapi_key: Optional[str] = None
    thesportsdb_key: Optional[str] = None
    balldontlie_key: Optional[str] = None

    # Worker & polling defaults
    sports_bot_poll_interval: int = 15
    sports_bot_discovery_interval: int = 300
    sports_bot_max_concurrency: int = 4
    sports_bot_edit_delay_seconds: float = 2.0
    sports_bot_backend_port: int = 8001
    sports_bot_internal_secret: str = "jp_sports_bot_internal_2026"

    # Security: never log secrets
    jwt_secret: str = "48faa3a54d28680a66104aa5c94df471a857b200"


@lru_cache
def get_settings() -> Settings:
    return Settings()
