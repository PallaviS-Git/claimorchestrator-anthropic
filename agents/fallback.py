"""Rule-based agent fallbacks when Claude is unavailable."""

from config.settings import get_settings
from schemas.agent_outputs import (
    CommunicationOutput,
    DecisionOutput,
    DocumentVerificationOutput,
    FraudDetectionOutput,
    FraudRecommendation,
    IntakeOutput,
    PayoutEstimationOutput,
)
from schemas.claim import NormalizedClaim
from schemas.workflow_state import ClaimWorkflowState, FinalDecision
from tools.registry import ToolRegistry
from tools.base import ToolContext


class AgentFallback:
    """Deterministic outputs mirroring specialist agent schemas."""

    def __init__(self, tools: ToolRegistry) -> None:
        self.tools = tools
        self.settings = get_settings()

    async def intake(self, state: ClaimWorkflowState) -> IntakeOutput:
        claim = state.raw_claim
        if not claim:
            raise ValueError("No raw claim on state")
        missing: list[str] = []
        if not claim.incident_date:
            missing.append("incident_date")
        if not claim.claimant_name:
            missing.append("claimant_name")
        if not claim.policy_number:
            missing.append("policy_number")
        if not claim.documents:
            missing.append("documents")
        is_complete = len(missing) == 0
        state.normalized_claim = NormalizedClaim(
            claim_id=claim.claim_id,
            customer_id=claim.customer_id,
            policy_type=claim.policy_type,
            policy_number=claim.policy_number,
            incident_description=claim.incident_description,
            incident_date=claim.incident_date,
            claimant_name=claim.claimant_name,
            estimated_damage=claim.estimated_damage,
            documents=claim.documents,
            missing_fields=missing,
            is_complete=is_complete,
            confidence_score=0.85 if is_complete else 0.5,
        )
        return IntakeOutput(
            normalized_claim_id=claim.claim_id,
            missing_fields=missing,
            is_complete=is_complete,
            confidence_score=state.normalized_claim.confidence_score,
            notes="Fallback intake: rule-based validation",
        )

    async def document_verification(self, state: ClaimWorkflowState) -> DocumentVerificationOutput:
        claim = state.normalized_claim or state.raw_claim
        if not claim:
            raise ValueError("No claim data")
        docs = claim.documents if hasattr(claim, "documents") else []
        ctx = ToolContext(claim_id=state.claim_id, state=state)
        confidences: list[float] = []
        all_fields: dict[str, str] = {}
        for doc in docs:
            result = await self.tools.execute(
                "ocr_extract",
                {"document_path": doc, "provider": "primary"},
                ctx,
            )
            if result.success:
                confidences.append(result.data.get("confidence", 0))
                all_fields.update(result.data.get("fields", {}))
        ocr_conf = sum(confidences) / len(confidences) if confidences else 0.0
        auth_conf = min(ocr_conf + 0.1, 1.0) if ocr_conf >= self.settings.ocr_confidence_threshold else ocr_conf
        return DocumentVerificationOutput(
            documents_verified=auth_conf >= self.settings.doc_auth_escalate_min and not (
                ocr_conf < self.settings.ocr_confidence_threshold
            ),
            authenticity_confidence=round(auth_conf, 2),
            ocr_confidence=round(ocr_conf, 2),
            tamper_detected=ocr_conf < 0.5,
            verification_notes="Fallback: OCR tool results aggregated",
            extracted_fields=all_fields,
        )

    async def fraud_detection(self, state: ClaimWorkflowState) -> FraudDetectionOutput:
        claim = state.normalized_claim or state.raw_claim
        if not claim:
            raise ValueError("No claim data")
        ctx = ToolContext(claim_id=state.claim_id, state=state)
        customer_id = claim.customer_id
        fraud = await self.tools.execute(
            "fraud_check",
            {
                "customer_id": customer_id,
                "claim_id": state.claim_id,
                "incident_description": claim.incident_description,
                "estimated_damage": claim.estimated_damage,
            },
            ctx,
        )
        search = await self.tools.execute(
            "claim_database_search",
            {
                "query": claim.incident_description,
                "customer_id": customer_id,
                "duplicate_check": True,
            },
            ctx,
        )
        risk = fraud.data.get("risk_score", 0.0) if fraud.success else 0.5
        signals = list(fraud.data.get("signals", []))
        if search.success and search.data.get("duplicate_detected"):
            signals.append("duplicate_claim_pattern")
            risk = min(risk + 0.15, 1.0)
        if len(signals) >= 2:
            risk = min(risk + 0.15, 1.0)
        rec = fraud.data.get("recommendation", "clear") if fraud.success else "investigate"
        try:
            recommendation = FraudRecommendation(rec)
        except ValueError:
            recommendation = FraudRecommendation.INVESTIGATE
        return FraudDetectionOutput(
            fraud_risk_score=risk,
            signals=signals,
            recommendation=recommendation,
            explanation="Fallback: tool-based fraud assessment",
            used_cached_model=fraud.data.get("used_cached_model", False) if fraud.success else True,
            reassessment_count=state.retries.fraud_reassessment,
        )

    async def payout_estimation(self, state: ClaimWorkflowState) -> PayoutEstimationOutput:
        claim = state.normalized_claim or state.raw_claim
        if not claim:
            raise ValueError("No claim data")
        ctx = ToolContext(claim_id=state.claim_id, state=state)
        policy = await self.tools.execute(
            "policy_lookup", {"customer_id": claim.customer_id}, ctx
        )
        limit = policy.data.get("coverage_limit", 10000) if policy.success else 10000
        deductible = policy.data.get("deductible", 500) if policy.success else 500
        estimated = max(claim.estimated_damage - deductible, 0)
        return PayoutEstimationOutput(
            estimated_payout=min(estimated, limit),
            policy_limit=limit,
            deductible=deductible,
            within_limits=estimated <= limit,
            adjustment_notes="Fallback: damage minus deductible capped at policy limit",
        )

    def decision(self, state: ClaimWorkflowState) -> DecisionOutput:
        settings = self.settings
        fraud = state.fraud_detection.fraud_risk_score if state.fraud_detection else 1.0
        payout = state.payout_estimation.estimated_payout if state.payout_estimation else 0
        docs_ok = state.document_verification.documents_verified if state.document_verification else False
        auth = (
            state.document_verification.authenticity_confidence
            if state.document_verification
            else 0
        )
        reasons: list[str] = []
        if fraud > settings.fraud_escalate_min:
            reasons.append("high_fraud_risk")
        if auth < settings.doc_auth_escalate_min:
            reasons.append("low_doc_authenticity")
        if payout > settings.payout_escalate_min:
            reasons.append("large_payout")
        if state.degraded_mode:
            reasons.append("api_failure")
        if state.human_review:
            action = state.human_review.action.value
            return DecisionOutput(
                final_decision=action,
                reasoning=f"Human override: {state.human_review.comments}",
                escalation_required=action == FinalDecision.ESCALATE.value,
                escalation_reasons=reasons,
                confidence=0.95,
            )
        if reasons:
            return DecisionOutput(
                final_decision=FinalDecision.ESCALATE.value,
                reasoning="Fallback decision: escalation thresholds met",
                escalation_required=True,
                escalation_reasons=reasons,
                confidence=0.7,
            )
        if (
            fraud < settings.fraud_auto_approve_max
            and payout <= settings.payout_auto_approve_max
            and docs_ok
        ):
            return DecisionOutput(
                final_decision=FinalDecision.APPROVE.value,
                reasoning="Fallback decision: auto-approve rules satisfied",
                escalation_required=False,
                confidence=0.8,
            )
        if fraud > 0.5:
            return DecisionOutput(
                final_decision=FinalDecision.REJECT.value,
                reasoning="Fallback decision: elevated fraud risk",
                escalation_required=False,
                confidence=0.75,
            )
        return DecisionOutput(
            final_decision=FinalDecision.ESCALATE.value,
            reasoning="Fallback decision: insufficient confidence for auto action",
            escalation_required=True,
            escalation_reasons=["low_confidence"],
            confidence=0.5,
        )

    async def communication(self, state: ClaimWorkflowState) -> CommunicationOutput:
        decision = state.decision.final_decision if state.decision else "pending"
        claim_id = state.claim_id
        customer_msg = (
            f"Dear customer, your claim {claim_id} status is: {decision}. "
            "We will contact you if additional information is needed."
        )
        adjuster = (
            f"Claim {claim_id}: decision={decision}. "
            f"Fraud score={getattr(state.fraud_detection, 'fraud_risk_score', 'n/a')}. "
            f"Payout={getattr(state.payout_estimation, 'estimated_payout', 'n/a')}."
        )
        ctx = ToolContext(claim_id=state.claim_id, state=state)
        await self.tools.execute(
            "email_notification",
            {
                "recipient": "customer@example.com",
                "subject": f"Claim {claim_id} update",
                "body": customer_msg,
                "escalation_alert": decision == FinalDecision.ESCALATE.value,
            },
            ctx,
        )
        return CommunicationOutput(
            customer_message=customer_msg,
            adjuster_summary=adjuster,
            audit_log=f"Fallback communication sent for {claim_id}",
        )
