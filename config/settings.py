"""Application configuration via environment variables."""

from functools import lru_cache

from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    anthropic_api_key: str = ""
    anthropic_model: str = "claude-sonnet-4-20250514"
    anthropic_fallback_model: str = "claude-3-5-haiku-20241022"

    policy_api_url: str = "http://localhost:8001"
    fraud_api_url: str = "http://localhost:8001"
    ocr_api_url: str = "http://localhost:8001"

    redis_url: str = "redis://localhost:6379/0"
    sqlite_path: str = "data/claims.db"
    use_redis: bool = False

    max_intake_retries: int = 3
    max_ocr_retries: int = 3
    max_fraud_reassessment_loops: int = 3
    tool_timeout_seconds: float = 5.0
    fraud_api_max_retries: int = 3

    fraud_auto_approve_max: float = 0.2
    fraud_escalate_min: float = 0.7
    doc_auth_escalate_min: float = 0.6
    payout_auto_approve_max: float = 5000.0
    payout_escalate_min: float = 10000.0
    ocr_confidence_threshold: float = 0.75

    log_level: str = "INFO"
    log_prompts: bool = False

    # Skip HTTP calls and use in-process mocks (fast tests / offline dev)
    use_mock_apis: bool = False

    # Use rule-based agent fallbacks instead of Claude (tests / offline)
    use_mock_agents: bool = False


@lru_cache
def get_settings() -> Settings:
    return Settings()
