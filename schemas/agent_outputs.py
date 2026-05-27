"""Structured outputs from each specialist agent."""

from enum import StrEnum

from pydantic import BaseModel, Field


class IntakeOutput(BaseModel):
    normalized_claim_id: str
    missing_fields: list[str] = Field(default_factory=list)
    is_complete: bool = False
    confidence_score: float = Field(ge=0, le=1, default=0.0)
    notes: str = ""


class DocumentVerificationOutput(BaseModel):
    documents_verified: bool = False
    authenticity_confidence: float = Field(ge=0, le=1, default=0.0)
    ocr_confidence: float = Field(ge=0, le=1, default=0.0)
    tamper_detected: bool = False
    verification_notes: str = ""
    extracted_fields: dict[str, str] = Field(default_factory=dict)


class FraudRecommendation(StrEnum):
    CLEAR = "clear"
    MONITOR = "monitor"
    INVESTIGATE = "investigate"
    BLOCK = "block"


class FraudDetectionOutput(BaseModel):
    fraud_risk_score: float = Field(ge=0, le=1, default=0.0)
    signals: list[str] = Field(default_factory=list)
    recommendation: FraudRecommendation = FraudRecommendation.CLEAR
    explanation: str = ""
    used_cached_model: bool = False
    reassessment_count: int = 0


class PayoutEstimationOutput(BaseModel):
    estimated_payout: float = Field(ge=0, default=0.0)
    policy_limit: float = Field(ge=0, default=0.0)
    deductible: float = Field(ge=0, default=0.0)
    within_limits: bool = True
    adjustment_notes: str = ""


class DecisionOutput(BaseModel):
    final_decision: str
    reasoning: str
    escalation_required: bool = False
    escalation_reasons: list[str] = Field(default_factory=list)
    confidence: float = Field(ge=0, le=1, default=0.0)


class CommunicationOutput(BaseModel):
    customer_message: str = ""
    adjuster_summary: str = ""
    audit_log: str = ""
