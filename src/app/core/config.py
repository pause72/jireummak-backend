from functools import lru_cache

from pydantic import BaseModel, Field, SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class ProviderPrice(BaseModel):
    input_per_million: float = Field(default=0, ge=0, allow_inf_nan=False)
    output_per_million: float = Field(default=0, ge=0, allow_inf_nan=False)
    per_call_usd: float = Field(default=0, ge=0, allow_inf_nan=False)


class Settings(BaseSettings):
    app_env: str = "local"
    api_max_body_bytes: int = Field(default=65536, ge=32768, le=1048576)
    firebase_project_id: str = "jireummak"
    openai_api_key: SecretStr = SecretStr("")
    openai_model: str = "gpt-6-luna"
    anthropic_api_key: SecretStr = SecretStr("")
    anthropic_model: str = ""
    jev_api_key: SecretStr = SecretStr("")
    jev_model: str = "typesafe/jev-1.14"
    jev_min_confidence: float = Field(default=0.65, ge=0, le=1)
    ai_policy_version: str = "1.0"
    ai_quota_enabled: bool = True
    ai_daily_limit: int = Field(default=30, ge=1)
    ai_monthly_limit: int = Field(default=500, ge=1)
    ai_max_output_tokens: int = Field(default=700, ge=100, le=1400)
    ai_circuit_failures: int = Field(default=3, ge=1)
    ai_circuit_cooldown_seconds: int = Field(default=60, ge=1)
    ai_provider_prices: dict[str, ProviderPrice] = Field(default_factory=dict)
    # 사용자 횟수 한도와 별개로 같은 Firebase 프로젝트의 모든 서버가 공유한다.
    ai_service_budget_enabled: bool = True
    ai_service_monthly_budget_usd: float = Field(default=20, ge=0.000001, allow_inf_nan=False)

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")


@lru_cache
def get_settings() -> Settings:
    return Settings()
