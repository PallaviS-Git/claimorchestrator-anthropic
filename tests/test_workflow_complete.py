"""End-to-end tests for the complete claims workflow."""

import pytest

from schemas.claim import ClaimInput, ClaimSubmission
from schemas.workflow_state import (
    ClaimStatus,
    FinalDecision,
    HumanReviewInput,
    WorkflowPhase,
)
from workflows.orchestrator import ClaimWorkflowOrchestrator


def _complete_claim(claim_id: str, customer_id: str = "CUS-LOW", damage: float = 1200):
    return ClaimInput(
        claim_id=claim_id,
        customer_id=customer_id,
        policy_type="Auto",
        incident_description="Minor parking lot scratch",
        estimated_damage=damage,
        documents=["repair_invoice.pdf"],
        policy_number=f"POL-{customer_id}",
        incident_date="2025-05-10",
        claimant_name="Jane Doe",
    )


@pytest.mark.asyncio
async def test_complete_workflow_approve(tmp_path):
    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()
    state = await orch.start_claim(
        ClaimSubmission(claim=_complete_claim("CLM-E2E-1"))
    )
    assert state.phase == WorkflowPhase.DONE
    assert state.status == ClaimStatus.COMPLETED
    assert state.intake and state.document_verification
    assert state.fraud_detection and state.payout_estimation
    assert state.decision and state.communication
    assert state.decision.final_decision == "approve"
    assert len(state.audit_trail) > 5
    assert len(state.execution_trace) >= 1
    audit = await orch.get_audit_log("CLM-E2E-1")
    assert "CLM-E2E-1" in audit
    assert state.communication.audit_log
    await orch.shutdown()


@pytest.mark.asyncio
async def test_fraud_escalation_and_human_resume(tmp_path):
    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()
    state = await orch.start_claim(
        ClaimSubmission(
            claim=_complete_claim(
                "CLM-E2E-FRAUD",
                "CUS-921",
                4800,
            ).model_copy(
                update={"incident_description": "Rear-end collision bumper damage"}
            )
        )
    )
    assert state.status == ClaimStatus.AWAITING_HUMAN
    assert state.phase == WorkflowPhase.HUMAN_REVIEW
    assert any(r.value == "high_fraud_risk" for r in state.escalation_reasons)

    resumed = await orch.submit_human_review(
        "CLM-E2E-FRAUD",
        HumanReviewInput(action=FinalDecision.APPROVE, comments="Adjuster verified"),
    )
    assert resumed.phase == WorkflowPhase.DONE
    assert resumed.decision.final_decision == "approve"
    await orch.shutdown()


@pytest.mark.asyncio
async def test_large_payout_escalation(tmp_path):
    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()
    state = await orch.start_claim(
        ClaimSubmission(claim=_complete_claim("CLM-E2E-BIG", "CUS-LOW", 15000))
    )
    assert state.status == ClaimStatus.AWAITING_HUMAN
    assert any(r.value == "large_payout" for r in state.escalation_reasons)
    await orch.shutdown()


@pytest.mark.asyncio
async def test_all_six_tools_registered():
    from tools.registry import build_default_registry

    reg = build_default_registry()
    assert "human_approval" in reg.list_names()
    assert len(reg.list_names()) == 6


@pytest.mark.asyncio
async def test_intake_retry_incomplete(tmp_path):
    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()
    state = await orch.start_claim(
        ClaimSubmission(
            claim=ClaimInput(
                claim_id="CLM-INCOMPLETE",
                customer_id="CUS-LOW",
                policy_type="Auto",
                incident_description="Unknown incident",
                estimated_damage=500,
                documents=[],
            )
        )
    )
    assert state.retries.intake >= 1
    assert state.intake is not None
    await orch.shutdown()
