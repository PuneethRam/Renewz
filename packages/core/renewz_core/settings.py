"""Runtime configuration. Every secret comes from the environment, injected by the host.

`.env.example` lists names only. Never commit values.
"""

from __future__ import annotations

from functools import lru_cache

from pydantic import SecretStr, field_validator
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

    # LLM providers, in fallback order. `mock` is the default so local dev and CI never call a
    # real provider. Real values: ["anthropic", "openai"].
    llm_providers: list[str] = ["mock"]
    anthropic_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    # Model per purpose; "default" applies to any purpose not listed. Changing a model means
    # rerunning the calibration fixtures before release (fairness note, model-drift control).
    anthropic_models: dict[str, str] = {"default": "claude-opus-5-5"}
    openai_models: dict[str, str] = {"default": "gpt-5"}
    llm_timeout_s: float = 120.0
    llm_max_output_tokens: int = 16000
    # USD per million tokens as [input, output], for llm_call.cost_usd_micros. Unknown model → 0.
    llm_prices_per_mtok: dict[str, tuple[float, float]] = {
        "claude-opus-5-5": (4.0, 20.0),
        "claude-sonnet-5-5": (2.0, 10.0),
        "claude-haiku-4-5": (1.0, 5.0),
    }
    # Hard cap on input tokens summed over every LLM call in one evaluation.
    evaluation_max_input_tokens: int = 200_000

    # Where snapshots and raw LLM responses go: "s3" (R2/S3/MinIO) or "local" (a directory).
    blob_backend: str = "local"
    blob_local_dir: str = "var/blobs"

    # Signs employer/reviewer login and session tokens. Required outside local/test.
    session_secret: SecretStr | None = None
    login_token_ttl_s: int = 15 * 60
    session_ttl_s: int = 12 * 60 * 60
    web_base_url: str = "http://localhost:3000"
    invite_ttl_days: int = 14

    github_token: SecretStr | None = None  # optional; raises GitHub API rate limits for public repos
    github_api_url: str = "https://api.github.com"
    snapshot_max_commits: int = 250
    snapshot_commit_details: int = 40  # per-commit stats are one API call each

    snapshot_max_bytes: int = 50 * 1024 * 1024
    snapshot_max_files: int = 5000
    snapshot_timeout_s: int = 60

    @field_validator("database_url")
    @classmethod
    def _psycopg_driver(cls, url: str) -> str:
        # Hosts such as Railway hand out postgres:// or postgresql:// URLs; SQLAlchemy would
        # pick psycopg2 for those, which is not installed.
        for prefix in ("postgres://", "postgresql://"):
            if url.startswith(prefix):
                return "postgresql+psycopg://" + url[len(prefix) :]
        return url

    @property
    def is_dev(self) -> bool:
        return self.env in ("local", "test")


@lru_cache
def get_settings() -> Settings:
    return Settings()
