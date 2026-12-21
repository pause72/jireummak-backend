from functools import lru_cache

from pydantic import Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    app_env: str = "local"
    firebase_project_id: str = "jireummak"
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-4.1-mini"
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = ""
    jev_api_key: SecretStr = SecretStr("")
    jev_model: str = "typesafe/jev-1.14"
    jev_min_confidence: float = Field(default=0.65, ge=0, le=1)
    ai_policy_version: str = "1.0"
    ai_quota_enabled: bool = True
    ai_daily_limit: int = Field(default=30, ge=1)
    ai_monthly_limit: int = Field(default=500, ge=1)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
