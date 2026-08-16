from __future__ import annotations
from dataclasses import dataclass
import os


@dataclass(frozen=True)
class Settings:
    database_url: str = os.getenv("DATABASE_URL", "sqlite:///./procurement.db")
    redis_url: str = os.getenv("REDIS_URL", "redis://localhost:6379/0")
    api_key: str = os.getenv("API_KEY", "change-me")
    ingest_synchronous: bool = os.getenv("INGEST_SYNCHRONOUS", "true").lower() == "true"
    environment: str = os.getenv("ENVIRONMENT", "development")


settings = Settings()
