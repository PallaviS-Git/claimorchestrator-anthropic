"""Structured outputs returned by Claude-callable tools."""

from pydantic import BaseModel, Field


class PolicyLookupOutput(BaseModel):
    customer_id: str
    policy_active: bool
    coverage_limit: float = Field(ge=0)
    deductible: float = Field(ge=0)
    policy_number: str | None = None
    policy_type: str | None = None
    source: str = "api"


class FraudCheckOutput(BaseModel):
    risk_score: float = Field(ge=0, le=1)
    signals: list[str] = Field(default_factory=list)
    recommendation: str = "clear"
    source: str = "api"
    used_cached_model: bool = False


class OcrOutput(BaseModel):
    document_path: str
    extracted_text: str
    confidence: float = Field(ge=0, le=1)
    provider: str
    fields: dict[str, str] = Field(default_factory=dict)


class ClaimSearchMatch(BaseModel):
    claim_id: str
    customer_id: str
    similarity_score: float = Field(ge=0, le=1)
    incident_description: str
    payout_amount: float | None = None
    status: str = "closed"


class ClaimSearchOutput(BaseModel):
    query: str
    matches: list[ClaimSearchMatch] = Field(default_factory=list)
    duplicate_detected: bool = False
    total_historical_payout: float = 0.0


class EmailNotificationOutput(BaseModel):
    message_id: str
    recipient: str
    subject: str
    channel: str = "email"
    sent: bool = False
    escalation_alert: bool = False
