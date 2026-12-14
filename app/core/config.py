"""Environment-backed application settings."""

import os
import json

from dotenv import load_dotenv
from pydantic import BaseModel, Field

load_dotenv()


class Settings(BaseModel):
    app_name: str = "CallProof Backend"
    app_version: str = "0.1.0"
    database_url: str = Field(default_factory=lambda: os.getenv("CALLPROOF_DATABASE_URL", "sqlite:///./callproof.db"))
    teleexpert_base_url: str = Field(default_factory=lambda: os.getenv("TELEEXPERT_BASE_URL") or os.getenv("TELEXPERT_BASE_URL", ""))
    teleexpert_api_key: str = Field(default_factory=lambda: os.getenv("TELEEXPERT_API_KEY") or os.getenv("TELEXPERT_API_KEY", ""), repr=False)
    recruitment_operator_token: str = Field(default_factory=lambda: os.getenv("PROOFCALL_RECRUITMENT_OPERATOR_TOKEN", ""), repr=False)
    recruitment_webhook_url: str = Field(default_factory=lambda: os.getenv("PROOFCALL_RECRUITMENT_WEBHOOK_URL", ""))
    recruitment_company_gateway_groups: dict[str, list[str]] = Field(
        default_factory=lambda: json.loads(os.getenv("PROOFCALL_COMPANY_GATEWAY_GROUPS", "{}"))
    )
    recruitment_schedule_starts_per_minute: int = Field(default_factory=lambda: int(os.getenv("PROOFCALL_SCHEDULE_STARTS_PER_MINUTE", "10")), ge=1, le=60)
    recruitment_scheduled_calls_enabled: bool = Field(default_factory=lambda:
        os.getenv("PROOFCALL_SCHEDULED_CALLS_ENABLED", "false").lower() in {"true", "1", "yes"})
    teleexpert_timeout_seconds: int = Field(
        default_factory=lambda: int(os.getenv("TELEXPERT_TIMEOUT_SECONDS", "30"))
    )
    teleexpert_webhook_url: str = Field(default_factory=lambda: os.getenv("TELEXPERT_WEBHOOK_URL", ""))
    teleexpert_webhook_secret: str = Field(
        default_factory=lambda: os.getenv("TELEEXPERT_WEBHOOK_SECRET") or os.getenv("TELEXPERT_WEBHOOK_SECRET", ""), repr=False
    )
    teleexpert_answer_timeout_seconds: int = Field(
        default_factory=lambda: int(os.getenv("TELEXPERT_ANSWER_TIMEOUT_SECONDS", "45"))
    )
    scheduler_enabled: bool = Field(
        default_factory=lambda: os.getenv("CALLPROOF_SCHEDULER_ENABLED", "true").lower() in {"1", "true", "yes", "on"}
    )
    scheduler_interval_seconds: int = Field(
        default_factory=lambda: max(1, int(os.getenv("CALLPROOF_SCHEDULER_INTERVAL_SECONDS", "10")))
    )
    callwise_response_dir: str = Field(
        default_factory=lambda: os.getenv("CALLWISE_RESPONSE_DIR", "data/callwise_responses")
    )
    callwise_audio_dir: str = Field(
        default_factory=lambda: os.getenv("CALLWISE_AUDIO_DIR", "data/callwise_audio")
    )
    callwise_test_worker_ids: set[str] = Field(
        default_factory=lambda: {
            item.strip()
            for item in os.getenv("CALLWISE_TEST_WORKER_IDS", "").split(",")
            if item.strip()
        }
    )


settings = Settings()
