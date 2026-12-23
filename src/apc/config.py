"""Settings, read from environment variables (and a local .env file in development)."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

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

    # Paths
    manifest_path: Path = REPO_ROOT / "data" / "manifest.csv"
    companies_path: Path = REPO_ROOT / "data" / "companies.csv"

    @property
    def database_url(self) -> str:
        """SQLAlchemy URL (used by Alembic)."""
        pw = self.postgres_password.get_secret_value()
        return (
            f"postgresql+psycopg://{self.postgres_user}:{pw}@"
            f"{self.postgres_host}:{self.postgres_port}/{self.postgres_db}"
        )

    @property
    def psycopg_conninfo(self) -> str:
        pw = self.postgres_password.get_secret_value()
        return (
            f"host={self.postgres_host} port={self.postgres_port} dbname={self.postgres_db} "
            f"user={self.postgres_user} password={pw}"
        )


@lru_cache
def get_settings() -> Settings:
    return Settings()
