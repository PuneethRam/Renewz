"""Runtime configuration. Every secret comes from the environment, injected by the host.

`.env.example` lists names only. Never commit values.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_prefix="RENEWZ_", env_file=".env", extra="ignore")

    env: str = "local"
    database_url: str = "postgresql+psycopg://renewz:renewz@localhost:5432/renewz"
    redis_url: str = "redis://localhost:6379/0"

    s3_endpoint_url: str | None = "http://localhost:9000"
    s3_bucket: str = "renewz-local"
    s3_access_key_id: SecretStr | None = None
    s3_secret_access_key: SecretStr | None = None

    # LLM providers. `mock` is the default so local dev and CI never call a real provider.
    llm_providers: list[str] = ["mock"]
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None

    # Signs employer/reviewer login and session tokens. Required outside local/test.
    session_secret: SecretStr | None = None
    login_token_ttl_s: int = 15 * 60
    session_ttl_s: int = 12 * 60 * 60
    web_base_url: str = "http://localhost:3000"
    invite_ttl_days: int = 14

    github_token: SecretStr | None = None  # optional; raises GitHub API rate limits for public repos

    snapshot_max_bytes: int = 50 * 1024 * 1024
    snapshot_max_files: int = 5000
    snapshot_timeout_s: int = 60

    @property
    def is_dev(self) -> bool:
        return self.env in ("local", "test")


@lru_cache
def get_settings() -> Settings:
    return Settings()
