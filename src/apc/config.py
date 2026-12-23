"""Settings, read from environment variables (and a local .env file in development)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Postgres
    postgres_host: str = "localhost"
    postgres_port: int = 5432
    postgres_db: str = "apc"
    postgres_user: str = "apc"
    postgres_password: SecretStr = SecretStr("")

    # S3-compatible object store
    s3_endpoint_url: str = "http://localhost:9000"
    s3_bucket: str = "apc"
    s3_access_key: SecretStr = SecretStr("")
    s3_secret_key: SecretStr = SecretStr("")
    s3_region: str = "us-east-1"

    # Downloader etiquette
    http_user_agent: str = (
        "ask-pakistan-companies/0.1 (+https://github.com/haiderimran019/ask-pakistan-companies)"
    )
    http_min_interval_seconds: float = Field(default=3.0, ge=1.0)
    http_timeout_seconds: float = 60.0
    http_max_attempts: int = Field(default=4, ge=1, le=10)
    http_max_bytes: int = 150 * 1024 * 1024  # annual reports are large, but not this large
    http_deadline_seconds: float = 600.0  # whole-download limit, catches trickling servers

    # LLM (any OpenAI-compatible endpoint; default local Ollama at $0)
    llm_provider: Literal["openai_compatible", "disabled"] = "openai_compatible"
    llm_base_url: str = "http://localhost:11434/v1"
    llm_model: str = "qwen3:8b"
    llm_api_key: SecretStr = SecretStr("")
    llm_timeout_seconds: float = Field(default=120.0, gt=0)
    llm_max_output_tokens: int = Field(default=600, ge=16, le=8000)
    # USD per million tokens, used for spend tracking; 0 for local models.
    llm_price_in_per_mtok: float = Field(default=0.0, ge=0)
    llm_price_out_per_mtok: float = Field(default=0.0, ge=0)

    # Embeddings
    embedding_base_url: str = "http://localhost:11434/v1"
    embedding_model: str = "nomic-embed-text"
    embedding_dim: int = Field(default=768, ge=8)
    embedding_api_key: SecretStr = SecretStr("")
    embedding_price_per_mtok: float = Field(default=0.0, ge=0)
    embedding_timeout_seconds: float = Field(default=60.0, gt=0)
    # nomic-embed-text expects task prefixes; set both to "" for models that don't.
    embedding_doc_prefix: str = "search_document: "
    embedding_query_prefix: str = "search_query: "

    # Hard daily cap across all LLM and embedding calls, checked before each call.
    daily_spend_cap_usd: float = Field(default=0.50, ge=0)

    # Question-answering API. It connects with two least-privilege roles (migration 0008):
    # apc_reader computes answers (read-only sessions), apc_api only appends to the logs.
    api_reader_user: str = "apc_reader"
    api_reader_password: SecretStr = SecretStr("")
    api_writer_user: str = "apc_api"
    api_writer_password: SecretStr = SecretStr("")
    api_max_question_chars: int = Field(default=500, ge=20, le=2000)
    api_rate_per_minute: float = Field(default=10.0, gt=0)  # per client, token bucket
    api_rate_burst: int = Field(default=5, ge=1)
    api_request_timeout_seconds: float = Field(default=60.0, gt=0)
    api_cors_origins: list[str] = ["http://localhost:3000"]
    # Proxies whose X-Forwarded-For is believed. Empty = trust none, so a client can't pick
    # its own rate-limit bucket by sending the header. Only list a proxy that overwrites the
    # header (e.g. nginx `proxy_set_header X-Forwarded-For $remote_addr`). Not the Next.js
    # server: it passes a client-sent X-Forwarded-For through unchanged.
    api_trusted_proxies: list[str] = []
    narrative_top_k: int = Field(default=6, ge=1, le=20)

    # Paths
    manifest_path: Path = REPO_ROOT / "data" / "manifest.csv"
    companies_path: Path = REPO_ROOT / "data" / "companies.csv"

    @property
    def database_url(self) -> str:
        """SQLAlchemy URL (used by Alembic). Built with URL.create so a password containing
        '@', '/', ':' or '%' is escaped instead of corrupting the URL."""
        from sqlalchemy.engine import URL

        url = URL.create(
            "postgresql+psycopg",
            username=self.postgres_user,
            password=self.postgres_password.get_secret_value(),
            host=self.postgres_host,
            port=self.postgres_port,
            database=self.postgres_db,
        )
        return url.render_as_string(hide_password=False)

    @property
    def psycopg_conninfo(self) -> str:
        return self.role_conninfo(self.postgres_user, self.postgres_password)

    def role_conninfo(self, user: str, password: SecretStr) -> str:
        """libpq conninfo, quoted by psycopg so spaces, quotes or backslashes in a value
        can't inject extra parameters."""
        from psycopg.conninfo import make_conninfo

        return make_conninfo(
            host=self.postgres_host,
            port=self.postgres_port,
            dbname=self.postgres_db,
            user=user,
            password=password.get_secret_value(),
        )

    @property
    def reader_conninfo(self) -> str:
        return self.role_conninfo(self.api_reader_user, self.api_reader_password)

    @property
    def writer_conninfo(self) -> str:
        return self.role_conninfo(self.api_writer_user, self.api_writer_password)


@lru_cache
def get_settings() -> Settings:
    return Settings()
