"""Configuration for the Meraki Business Analysis stack.

All values are environment-driven so the same image runs locally (Docker
Compose) and in CI. The Meraki API key is read from ``MERAKI_API_KEY`` —
never hard-code it in the repository.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field


def _env(key: str, default: str | None = None) -> str:
    value = os.getenv(key, default)
    if value is None:
        raise RuntimeError(f"Missing required environment variable: {key}")
    return value


@dataclass(frozen=True)
class Settings:
    # --- Meraki dashboard API ------------------------------------------
    meraki_api_key: str = field(
        default_factory=lambda: os.getenv("MERAKI_API_KEY", "")
    )
    meraki_base_url: str = field(
        default_factory=lambda: os.getenv(
            "MERAKI_BASE_URL", "https://api.miovision.com/api/v2"
        )
    )
    meraki_org_id: str = field(
        default_factory=lambda: os.getenv("MERAKI_ORG_ID", "")
    )
    request_timeout: int = field(
        default_factory=lambda: int(os.getenv("MERAKI_TIMEOUT", "30"))
    )
    rate_limit_per_min: int = field(
        default_factory=lambda: int(os.getenv("MERAKI_RATE_LIMIT", "5"))
    )

    # --- PostgreSQL / SQLAlchemy 2.0 Core ------------------------------
    pg_host: str = field(default_factory=lambda: os.getenv("PGHOST", "postgres"))
    pg_port: int = field(default_factory=lambda: int(os.getenv("PGPORT", "5432")))
    pg_db: str = field(default_factory=lambda: os.getenv("PGDATABASE", "meraki"))
    pg_user: str = field(default_factory=lambda: os.getenv("PGUSER", "meraki"))
    pg_password: str = field(
        default_factory=lambda: os.getenv("PGPASSWORD", "meraki")
    )
    db_pool_size: int = field(default_factory=lambda: int(os.getenv("DB_POOL_SIZE", "5")))

    @property
    def sqlalchemy_url(self) -> str:
        """URL for SQLAlchemy 2.0 using the psycopg (v3) driver."""
        return (
            f"postgresql+psycopg://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_db}"
        )

    @property
    def dsn(self) -> str:
        """Plain libpq DSN used by Psycopg 3 COPY bulk loading."""
        return (
            f"host={self.pg_host} port={self.pg_port} dbname={self.pg_db} "
            f"user={self.pg_user} password={self.pg_password}"
        )


settings = Settings()
