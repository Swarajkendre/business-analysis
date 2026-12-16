"""Environment-driven settings for the data.gov.in MSME analytics stack."""
from __future__ import annotations

import os
from dataclasses import dataclass, field


@dataclass(frozen=True)
class Settings:
    # ---- data.gov.in Open Data API -------------------------------------
    api_key: str = field(default_factory=lambda: os.getenv("DATA_GOV_API_KEY", ""))
    resource_id: str = field(
        default_factory=lambda: os.getenv(
            "DATA_GOV_RESOURCE_ID",
            # "List of Units Registered under Factories Act 1948 in the state of Maharashtra"
            "35a4a5a3-b35b-4bd8-a259-4dbbb0fb6849",
        )
    )
    base_url: str = field(
        default_factory=lambda: os.getenv("DATA_GOV_BASE_URL", "https://api.data.gov.in/resource")
    )
    page_size: int = field(default_factory=lambda: int(os.getenv("DATA_GOV_PAGE_SIZE", "1000")))
    max_records: int = field(default_factory=lambda: int(os.getenv("DATA_GOV_MAX_RECORDS", "0")))  # 0 = all
    timeout: int = field(default_factory=lambda: int(os.getenv("DATA_GOV_TIMEOUT", "60")))

    # ---- PostgreSQL ------------------------------------------------------
    pg_host: str = field(default_factory=lambda: os.getenv("PGHOST", "localhost"))
    pg_port: int = field(default_factory=lambda: int(os.getenv("PGPORT", "5432")))
    pg_db: str = field(default_factory=lambda: os.getenv("PGDATABASE", "msme"))
    pg_user: str = field(default_factory=lambda: os.getenv("PGUSER", "msme"))
    pg_password: str = field(default_factory=lambda: os.getenv("PGPASSWORD", "msme"))
    pool_size: int = field(default_factory=lambda: int(os.getenv("DB_POOL_SIZE", "5")))

    @property
    def sqlalchemy_url(self) -> str:
        return (
            f"postgresql+psycopg://{self.pg_user}:{self.pg_password}"
            f"@{self.pg_host}:{self.pg_port}/{self.pg_db}"
        )

    @property
    def psycopg_conninfo(self) -> str:
        return (
            f"host={self.pg_host} port={self.pg_port} dbname={self.pg_db}"
            f" user={self.pg_user} password={self.pg_password}"
        )


def get_settings() -> Settings:
    return Settings()
