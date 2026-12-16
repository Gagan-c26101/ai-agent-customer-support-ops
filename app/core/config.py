from functools import lru_cache
from typing import Literal

from pydantic import Field
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AgentOps AI"
    app_env: str = "development"
    database_url: str = "postgresql+asyncpg://agentops:agentops@localhost:5432/agentops"
    migration_database_url: str = ""
    checkpoint_db_uri: str = "postgresql://agentops:agentops@localhost:5432/agentops"
    cors_origins: str = "http://localhost:3000"
    log_level: str = "INFO"
    max_request_chars: int = 4000
    llm_provider: Literal["none", "gemini"] = "none"
    gemini_api_key: str = Field(default="", repr=False)
    gemini_model: str = "gemini-2.5-flash"
    llm_timeout_seconds: float = Field(default=12.0, gt=0, le=60)
    llm_max_attempts: int = Field(default=2, ge=1, le=3)
    aws_region: str = "ap-south-1"
    memory_kms_key_id: str = Field(default="", repr=False)
    memory_local_encryption_key: str = Field(default="", repr=False)
    checkpoint_encryption_keys: str = Field(default="", repr=False)
    checkpoint_encryption_active_key_id: str = "v1"

    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
