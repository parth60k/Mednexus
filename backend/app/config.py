"""Application settings loaded from environment variables with production safety guards."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_ROOT_ENV = Path(__file__).resolve().parents[2] / ".env"

_INSECURE_JWT_PLACEHOLDERS = {
    "dev-only-change-in-production-mednexus-secret",
    "replace-with-a-long-random-secret-key",
    "changeme",
    "secret",
}


_ALLOWED_JWT_ALGORITHMS = {"HS256", "HS384", "HS512"}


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
    jwt_issuer: str = "mednexus-api"
    jwt_audience: str = "mednexus-client"
    jwt_access_token_expire_minutes: int = 480
    jwt_refresh_token_expire_days: int = 7
    cookie_samesite: Literal["lax", "strict", "none"] = "lax"

    login_rate_limit_max_attempts: int = 10
    login_rate_limit_window_seconds: int = 300
    login_rate_limit_ip_max_attempts: int = 30

    llm_provider: str = "none"
    llm_api_key: str = ""
    llm_model: str = ""
    llm_max_output_tokens: int = 300

    @model_validator(mode="after")
    def validate_production_security(self) -> Settings:
        if self.jwt_algorithm not in _ALLOWED_JWT_ALGORITHMS:
            raise ValueError(
                f"Unsupported JWT_ALGORITHM '{self.jwt_algorithm}'. "
                f"Allowed: {sorted(_ALLOWED_JWT_ALGORITHMS)}."
            )
        if self.jwt_access_token_expire_minutes < 1 or self.jwt_access_token_expire_minutes > 1440:
            raise ValueError("JWT_ACCESS_TOKEN_EXPIRE_MINUTES must be between 1 and 1440.")
        if self.app_env.lower() == "production":
            if (
                not self.jwt_secret_key
                or self.jwt_secret_key in _INSECURE_JWT_PLACEHOLDERS
                or len(self.jwt_secret_key) < 32
            ):
                raise ValueError(
                    "Production startup blocked: JWT_SECRET_KEY must be a non-placeholder "
                    "secret of at least 32 characters."
                )
            origins = self.cors_origin_list
            if not origins or any(o == "*" for o in origins):
                raise ValueError(
                    "Production startup blocked: CORS_ORIGINS must specify explicit origins "
                    "and must not contain '*'."
                )
            if "mednexus_dev_change_me" in self.database_url:
                raise ValueError(
                    "Production startup blocked: DATABASE_URL must not use "
                    "the default dev password."
                )
        return self

    @property
    def cors_origin_list(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]

    @property
    def cookie_secure(self) -> bool:
        return self.app_env.lower() == "production"

    @property
    def ai_mode(self) -> Literal["deterministic", "llm_enabled"]:
        if self.llm_provider.lower() != "none" and bool(self.llm_api_key.strip()):
            return "llm_enabled"
        return "deterministic"


@lru_cache
def get_settings() -> Settings:
    return Settings()
