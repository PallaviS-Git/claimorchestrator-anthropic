"""Escalation evaluation and human-in-the-loop support."""

from config.settings import get_settings
from schemas.workflow_state import (
    ClaimStatus,
    ClaimWorkflowState,
    EscalationReason,
    FinalDecision,
    WorkflowPhase,
)


def evaluate_escalation(state: ClaimWorkflowState) -> list[EscalationReason]:
    """Return escalation reasons triggered by current state."""
    settings = get_settings()
    reasons: list[EscalationReason] = []

    if state.fraud_detection and state.fraud_detection.fraud_risk_score >= settings.fraud_escalate_min:
        reasons.append(EscalationReason.HIGH_FRAUD_RISK)

    if state.payout_estimation and state.payout_estimation.estimated_payout >= settings.payout_escalate_min:
        reasons.append(EscalationReason.LARGE_PAYOUT)

    if state.document_verification:
        if (
            state.document_verification.authenticity_confidence
            < settings.doc_auth_escalate_min
        ):
            reasons.append(EscalationReason.LOW_DOC_AUTHENTICITY)
        if state.document_verification.tamper_detected:
            reasons.append(EscalationReason.CONFLICTING_DOCUMENTS)

    if state.degraded_mode:
        reasons.append(EscalationReason.API_FAILURE)

    if state.retries.ocr >= settings.max_ocr_retries:
        reasons.append(EscalationReason.RETRY_EXHAUSTED)

    if state.decision and state.decision.confidence < 0.6:
        reasons.append(EscalationReason.LOW_CONFIDENCE)

    return list(dict.fromkeys(reasons))


def apply_escalation(state: ClaimWorkflowState, reasons: list[EscalationReason]) -> ClaimWorkflowState:
    """Pause workflow for human review when escalation is required."""
    if not reasons:
        return state
    state.escalation_reasons = list(dict.fromkeys(state.escalation_reasons + reasons))
    state.status = ClaimStatus.AWAITING_HUMAN
    state.phase = WorkflowPhase.HUMAN_REVIEW
    state.add_audit(
        WorkflowPhase.HUMAN_REVIEW,
        "orchestrator",
        "escalated",
        reasons=[r.value for r in reasons],
    )
    return state


def should_escalate_from_decision(state: ClaimWorkflowState) -> bool:
    if state.human_review and state.human_review.action in (
        FinalDecision.APPROVE,
        FinalDecision.REJECT,
    ):
        return False
    if state.decision and state.decision.escalation_required:
        return True
    return bool(evaluate_escalation(state))


def resume_after_human(state: ClaimWorkflowState) -> ClaimWorkflowState:
    """Continue workflow after human review input."""
    if not state.human_review:
        return state
    state.status = ClaimStatus.IN_PROGRESS
    state.phase = WorkflowPhase.DECISION
    if state.human_review.action in (FinalDecision.APPROVE, FinalDecision.REJECT):
        state.escalation_reasons.clear()
    state.add_audit(
        WorkflowPhase.HUMAN_REVIEW,
        "orchestrator",
        "human_review_applied",
        action=state.human_review.action.value,
    )
    return state
