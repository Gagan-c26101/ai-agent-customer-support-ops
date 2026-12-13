from functools import lru_cache
from pydantic import SecretStr, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_name: str = "AgentOps AI"
    app_env: str = "development"
    api_key: SecretStr | None = None
    tenant_id: str = "local-dev"
    database_url: str = "postgresql+asyncpg://agentops:agentops@localhost:5432/agentops"
    checkpoint_db_uri: str = "postgresql://agentops:agentops@localhost:5432/agentops"
    cors_origins: str = "http://localhost:3000"
    log_level: str = "INFO"
    max_request_chars: int = 4000

    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore", case_sensitive=False)

    @model_validator(mode="after")
    def validate_production_secrets(self):
        if self.app_env.lower() == "production":
            if self.api_key is None:
                raise ValueError("API_KEY must be configured in production")
            if self.tenant_id == "local-dev":
                raise ValueError("TENANT_ID must be changed from the local development value")
        return self

    @property
    def allowed_origins(self) -> list[str]:
        return [origin.strip() for origin in self.cors_origins.split(",") if origin.strip()]


@lru_cache
def get_settings() -> Settings:
    return Settings()


settings = get_settings()
