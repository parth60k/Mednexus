"""Application settings loaded from environment variables."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=str(_ROOT_ENV),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    app_env: str = "development"
    app_name: str = "MEDNEXUS"
    api_prefix: str = "/api"
    cors_origins: str = "http://localhost:5173,http://127.0.0.1:5173"

    database_url: str = (
        "postgresql+psycopg://mednexus:mednexus_dev_change_me@localhost:5432/mednexus"
    )

    jwt_secret_key: str = "dev-only-change-in-production-mednexus-secret"
    jwt_algorithm: str = "HS256"
    jwt_access_token_expire_minutes: int = 480

    llm_provider: str = "none"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_max_output_tokens: int = 300

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def ai_mode(self) -> Literal["deterministic", "llm_enabled"]:
        if self.llm_provider.lower() != "none" and bool(self.llm_api_key.strip()):
            return "llm_enabled"
        return "deterministic"


@lru_cache
def get_settings() -> Settings:
    return Settings()
