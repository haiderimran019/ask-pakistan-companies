"""Settings: download etiquette and data paths. Environment variables, or a local .env file,
override the defaults (e.g. HTTP_MIN_INTERVAL_SECONDS=5). Nothing here is a secret."""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict

REPO_ROOT = Path(__file__).resolve().parents[2]
CACHE_DIR = REPO_ROOT / "data" / "cache"  # downloaded PDFs, never committed
PARSED_DIR = REPO_ROOT / "data" / "parsed"  # parsed pages, never committed


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    http_user_agent: str = (
        "ask-pakistan-companies/0.1 (+https://github.com/haiderimran019/ask-pakistan-companies)"
    )
    http_min_interval_seconds: float = Field(default=3.0, ge=1.0)
    http_timeout_seconds: float = 60.0
    http_max_attempts: int = Field(default=4, ge=1, le=10)
    http_max_bytes: int = 150 * 1024 * 1024  # annual reports are large, but not this large
    http_deadline_seconds: float = 600.0  # whole-download limit, catches trickling servers

    manifest_path: Path = REPO_ROOT / "data" / "manifest.csv"
    companies_path: Path = REPO_ROOT / "data" / "companies.csv"


@lru_cache
def get_settings() -> Settings:
    return Settings()
