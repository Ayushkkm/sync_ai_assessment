"""Application configuration loaded from environment variables."""

from __future__ import annotations

import json
from functools import lru_cache
from typing import Literal

from pydantic import BaseModel, Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class TokenIdentity(BaseModel):
    """Identity metadata mapped from an API bearer token."""

    identity: str
    company_id: str
    role: Literal["feed", "operations", "finance"]


class Settings(BaseSettings):
    """Runtime settings for database connections and authentication."""

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    database_url: str = Field(..., alias="DATABASE_URL")
    direct_database_url: str | None = Field(default=None, alias="DIRECT_DATABASE_URL")
    auth_tokens_json: str = Field(..., alias="AUTH_TOKENS_JSON")

    @property
    def effective_direct_database_url(self) -> str:
        """Return direct DB URL for migrations, falling back to DATABASE_URL."""
        return self.direct_database_url or self.database_url

    def load_token_map(self) -> dict[str, TokenIdentity]:
        """Parse AUTH_TOKENS_JSON into validated TokenIdentity objects."""
        raw = json.loads(self.auth_tokens_json)
        if not isinstance(raw, dict):
            raise ValueError("AUTH_TOKENS_JSON must be a JSON object mapping token -> identity")
        return {token: TokenIdentity.model_validate(meta) for token, meta in raw.items()}


@lru_cache
def get_settings() -> Settings:
    """Return cached Settings instance."""
    return Settings()
