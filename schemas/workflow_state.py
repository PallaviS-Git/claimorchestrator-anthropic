"""Workflow state models for claim processing lifecycle."""

from datetime import datetime, timezone
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from schemas.agent_outputs import (
    CommunicationOutput,
    DecisionOutput,
    DocumentVerificationOutput,
    FraudDetectionOutput,
    IntakeOutput,
    PayoutEstimationOutput,
)
from schemas.claim import ClaimInput, NormalizedClaim


class ClaimStatus(StrEnum):
    PENDING = "pending"
    IN_PROGRESS = "in_progress"
    AWAITING_HUMAN = "awaiting_human"
    COMPLETED = "completed"
    FAILED = "failed"


class WorkflowPhase(StrEnum):
    INTAKE = "intake"
    DOCUMENT_VERIFICATION = "document_verification"
    FRAUD_DETECTION = "fraud_detection"
    PAYOUT_ESTIMATION = "payout_estimation"
    DECISION = "decision"
    COMMUNICATION = "communication"
    HUMAN_REVIEW = "human_review"
    DONE = "done"


class FinalDecision(StrEnum):
    APPROVE = "approve"
    REJECT = "reject"
    ESCALATE = "escalate"


class EscalationReason(StrEnum):
    HIGH_FRAUD_RISK = "high_fraud_risk"
    LARGE_PAYOUT = "large_payout"
    LOW_DOC_AUTHENTICITY = "low_doc_authenticity"
    LOW_CONFIDENCE = "low_confidence"
    CONFLICTING_DOCUMENTS = "conflicting_documents"
    RETRY_EXHAUSTED = "retry_exhausted"
    API_FAILURE = "api_failure"
    HUMAN_OVERRIDE = "human_override"


class RetryCounters(BaseModel):
    intake: int = 0
    ocr: int = 0
    fraud_reassessment: int = 0
    fraud_api: int = 0
    tool_timeouts: int = 0


class ToolResultRecord(BaseModel):
    tool_name: str
    input: dict[str, Any]
    output: dict[str, Any] | None = None
    error: str | None = None
    latency_ms: float = 0.0
    attempt: int = 1
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class AuditEntry(BaseModel):
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    phase: WorkflowPhase
    agent: str
    event: str
    detail: dict[str, Any] = Field(default_factory=dict)


class HumanReviewInput(BaseModel):
    action: FinalDecision
    comments: str = ""
    override_recommendation: bool = False
    requested_fields: list[str] = Field(default_factory=list)


class ClaimWorkflowState(BaseModel):
    """Central state object persisted across the async workflow."""

    claim_id: str
    status: ClaimStatus = ClaimStatus.PENDING
    phase: WorkflowPhase = WorkflowPhase.INTAKE

    raw_claim: ClaimInput | None = None
    normalized_claim: NormalizedClaim | None = None
    customer_history: dict[str, Any] = Field(default_factory=dict)
    policy_details: dict[str, Any] = Field(default_factory=dict)

    intake: IntakeOutput | None = None
    document_verification: DocumentVerificationOutput | None = None
    fraud_detection: FraudDetectionOutput | None = None
    payout_estimation: PayoutEstimationOutput | None = None
    decision: DecisionOutput | None = None
    communication: CommunicationOutput | None = None

    retries: RetryCounters = Field(default_factory=RetryCounters)
    tool_results: list[ToolResultRecord] = Field(default_factory=list)
    audit_trail: list[AuditEntry] = Field(default_factory=list)

    escalation_reasons: list[EscalationReason] = Field(default_factory=list)
    human_review: HumanReviewInput | None = None
    degraded_mode: bool = False
    model_used: str = ""
    execution_trace: list[dict[str, Any]] = Field(default_factory=list)

    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    def touch(self) -> None:
        self.updated_at = datetime.now(timezone.utc)

    def add_audit(self, phase: WorkflowPhase, agent: str, event: str, **detail: Any) -> None:
        self.audit_trail.append(
            AuditEntry(phase=phase, agent=agent, event=event, detail=detail)
        )
        self.touch()
