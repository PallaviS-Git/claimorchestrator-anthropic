"""Build structured context payloads passed between specialist agents."""

from typing import Any

from schemas.workflow_state import ClaimWorkflowState, WorkflowPhase


class AgentContextBuilder:
    """Assembles prior agent outputs and claim data for Claude delegation."""

    @staticmethod
    def for_phase(state: ClaimWorkflowState, phase: WorkflowPhase) -> dict[str, Any]:
        base: dict[str, Any] = {
            "claim_id": state.claim_id,
            "phase": phase.value,
            "degraded_mode": state.degraded_mode,
            "retry_counts": state.retries.model_dump(),
            "escalation_reasons": [r.value for r in state.escalation_reasons],
        }
        if state.raw_claim:
            base["raw_claim"] = state.raw_claim.model_dump()
        if state.normalized_claim:
            base["normalized_claim"] = state.normalized_claim.model_dump()
        if state.customer_history:
            base["customer_history"] = state.customer_history
        if state.policy_details:
            base["policy_details"] = state.policy_details
        if state.human_review:
            base["human_review"] = state.human_review.model_dump()

        outputs = AgentContextBuilder.prior_outputs(state, phase)
        if outputs:
            base["prior_agent_outputs"] = outputs
        return base

    @staticmethod
    def prior_outputs(state: ClaimWorkflowState, until: WorkflowPhase) -> dict[str, Any]:
        """Include only outputs from phases completed before `until`."""
        phase_order = [
            WorkflowPhase.INTAKE,
            WorkflowPhase.DOCUMENT_VERIFICATION,
            WorkflowPhase.FRAUD_DETECTION,
            WorkflowPhase.PAYOUT_ESTIMATION,
            WorkflowPhase.DECISION,
            WorkflowPhase.COMMUNICATION,
        ]
        result: dict[str, Any] = {}
        mapping = {
            WorkflowPhase.INTAKE: ("intake", state.intake),
            WorkflowPhase.DOCUMENT_VERIFICATION: (
                "document_verification",
                state.document_verification,
            ),
            WorkflowPhase.FRAUD_DETECTION: ("fraud_detection", state.fraud_detection),
            WorkflowPhase.PAYOUT_ESTIMATION: (
                "payout_estimation",
                state.payout_estimation,
            ),
            WorkflowPhase.DECISION: ("decision", state.decision),
            WorkflowPhase.COMMUNICATION: ("communication", state.communication),
        }
        try:
            limit_idx = phase_order.index(until)
        except ValueError:
            limit_idx = len(phase_order)

        for ph in phase_order[:limit_idx]:
            key, val = mapping[ph]
            if val is not None:
                result[key] = val.model_dump()
        return result

    @staticmethod
    def reasoning_envelope(task: str, context: dict[str, Any]) -> str:
        """User message template requesting structured JSON reasoning."""
        import json

        return (
            f"<task>{task}</task>\n"
            f"<claim_context>\n{json.dumps(context, indent=2, default=str)}\n</claim_context>\n"
            "Respond with a single JSON object matching the output schema described in your "
            "system prompt. Include a `reasoning` field explaining your analysis."
        )
