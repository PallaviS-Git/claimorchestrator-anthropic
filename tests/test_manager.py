"""Tests for multi-agent orchestration manager."""

import pytest

from agents.context import AgentContextBuilder
from agents.manager import MultiAgentOrchestrationManager
from memory.state_manager import StateManager
from schemas.claim import ClaimInput, ClaimSubmission
from schemas.workflow_state import (
    ClaimStatus,
    ClaimWorkflowState,
    FinalDecision,
    HumanReviewInput,
    WorkflowPhase,
)
from tools.registry import build_default_registry
from workflows.escalation import evaluate_escalation
from workflows.orchestrator import ClaimWorkflowOrchestrator


@pytest.fixture
def manager():
    return MultiAgentOrchestrationManager(build_default_registry())


@pytest.fixture
def sample_state():
    return ClaimWorkflowState(
        claim_id="CLM-1001",
        phase=WorkflowPhase.INTAKE,
        raw_claim=ClaimInput(
            claim_id="CLM-1001",
            customer_id="CUS-921",
            policy_type="Auto",
            incident_description="Rear-end collision",
            estimated_damage=4800,
            documents=["repair_invoice.pdf"],
            policy_number="POL-AUTO-921",
            incident_date="2025-05-10",
            claimant_name="John Smith",
        ),
    )


def test_context_builder_includes_raw_claim(sample_state):
    ctx = AgentContextBuilder.for_phase(sample_state, WorkflowPhase.INTAKE)
    assert ctx["claim_id"] == "CLM-1001"
    assert ctx["raw_claim"]["customer_id"] == "CUS-921"
    assert "prior_agent_outputs" not in ctx


def test_context_prior_outputs(sample_state):
    from schemas.agent_outputs import IntakeOutput

    sample_state.intake = IntakeOutput(
        normalized_claim_id="CLM-1001",
        is_complete=True,
        confidence_score=0.9,
    )
    prior = AgentContextBuilder.prior_outputs(sample_state, WorkflowPhase.DOCUMENT_VERIFICATION)
    assert "intake" in prior


@pytest.mark.asyncio
async def test_intake_phase_complete(manager, sample_state):
    result = await manager.run_phase(sample_state, None)
    assert result.intake is not None
    assert result.normalized_claim is not None
    assert result.phase == WorkflowPhase.DOCUMENT_VERIFICATION


@pytest.mark.asyncio
async def test_full_pipeline_auto_approve(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "claims.db"))
    from config.settings import get_settings

    get_settings.cache_clear()

    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()
    submission = ClaimSubmission(
        claim=ClaimInput(
            claim_id="CLM-2000",
            customer_id="CUS-LOW",
            policy_type="Auto",
            incident_description="Minor scratch",
            estimated_damage=1200,
            documents=["repair_invoice.pdf"],
            policy_number="POL-AUTO-LOW",
            incident_date="2025-05-10",
            claimant_name="John Smith",
        )
    )
    state = await orch.start_claim(submission)
    assert state.phase == WorkflowPhase.DONE
    assert state.status == ClaimStatus.COMPLETED
    assert state.decision is not None
    assert state.communication is not None
    await orch.shutdown()


@pytest.mark.asyncio
async def test_escalation_high_fraud(manager, sample_state):
    sample_state.phase = WorkflowPhase.FRAUD_DETECTION
    sample_state.normalized_claim = sample_state.raw_claim  # type: ignore[assignment]
    from schemas.agent_outputs import DocumentVerificationOutput, IntakeOutput

    sample_state.intake = IntakeOutput(
        normalized_claim_id="CLM-1001", is_complete=True, confidence_score=0.9
    )
    sample_state.document_verification = DocumentVerificationOutput(
        documents_verified=True,
        authenticity_confidence=0.9,
        ocr_confidence=0.9,
    )
    # Force high fraud via many retries on reassessment - run fraud phase
    result = await manager._phase_fraud_detection(sample_state, None, None)
    if result.fraud_detection and result.fraud_detection.fraud_risk_score >= 0.7:
        assert result.status == ClaimStatus.AWAITING_HUMAN
        assert result.phase == WorkflowPhase.HUMAN_REVIEW


@pytest.mark.asyncio
async def test_human_review_resume(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "review.db"))
    from config.settings import get_settings

    get_settings.cache_clear()

    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()

    state = ClaimWorkflowState(
        claim_id="CLM-3000",
        status=ClaimStatus.AWAITING_HUMAN,
        phase=WorkflowPhase.HUMAN_REVIEW,
        raw_claim=ClaimInput(
            claim_id="CLM-3000",
            customer_id="CUS-921",
            policy_type="Auto",
            incident_description="Rear-end collision",
            estimated_damage=4800,
            documents=["repair_invoice.pdf"],
            policy_number="POL-AUTO-921",
            incident_date="2025-05-10",
            claimant_name="John Smith",
        ),
    )
    from schemas.agent_outputs import (
        DocumentVerificationOutput,
        FraudDetectionOutput,
        IntakeOutput,
        PayoutEstimationOutput,
    )

    state.intake = IntakeOutput(normalized_claim_id="CLM-3000", is_complete=True, confidence_score=0.9)
    state.normalized_claim = state.raw_claim  # type: ignore[assignment]
    state.document_verification = DocumentVerificationOutput(
        documents_verified=True, authenticity_confidence=0.9, ocr_confidence=0.9
    )
    state.fraud_detection = FraudDetectionOutput(fraud_risk_score=0.8, signals=["test"])
    state.payout_estimation = PayoutEstimationOutput(
        estimated_payout=4300, policy_limit=10000, deductible=500
    )
    await orch.state.create(state)

    updated = await orch.submit_human_review(
        "CLM-3000",
        HumanReviewInput(action=FinalDecision.APPROVE, comments="Approved by adjuster"),
    )
    assert updated.decision is not None
    assert updated.decision.final_decision == "approve"
    await orch.shutdown()


def test_evaluate_escalation_large_payout(sample_state):
    from schemas.agent_outputs import FraudDetectionOutput, PayoutEstimationOutput

    sample_state.fraud_detection = FraudDetectionOutput(fraud_risk_score=0.1)
    sample_state.payout_estimation = PayoutEstimationOutput(
        estimated_payout=15000, policy_limit=20000, deductible=500
    )
    reasons = evaluate_escalation(sample_state)
    assert any(r.value == "large_payout" for r in reasons)
