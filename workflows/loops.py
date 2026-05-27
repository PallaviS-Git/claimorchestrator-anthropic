"""Mandatory workflow loops: intake, OCR retry, fraud reassessment."""

from typing import Any, Awaitable, Callable

from config.settings import get_settings
from observability.logger import get_logger
from schemas.workflow_state import ClaimWorkflowState, EscalationReason, WorkflowPhase
from tools.base import ToolContext, ToolResult
from tools.registry import ToolRegistry

logger = get_logger(__name__)

ApplyFn = Callable[[ClaimWorkflowState, dict[str, Any]], None]
DelegateFn = Callable[..., Awaitable[Any]]


class IntakeLoop:
    """Loop 1: collect missing information until complete or retry limit."""

    def __init__(self, settings=None) -> None:
        self.settings = settings or get_settings()

    async def run(
        self,
        state: ClaimWorkflowState,
        delegate: DelegateFn,
        apply_output: ApplyFn,
        fallback_fn: Callable[[ClaimWorkflowState], Awaitable[Any]],
        *,
        span=None,
    ) -> ClaimWorkflowState:
        while state.retries.intake < self.settings.max_intake_retries:
            await delegate(
                "intake",
                state,
                "Validate and normalize the claim. List missing fields.",
                span=span,
                apply_output=apply_output,
                fallback_fn=fallback_fn,
            )
            output = state.intake
            if output and output.is_complete:
                logger.info("intake_loop_complete", claim_id=state.claim_id)
                break
            state.retries.intake += 1
            state.add_audit(
                WorkflowPhase.INTAKE,
                "intake_loop",
                "missing_info_retry",
                missing=output.missing_fields if output else [],
                attempt=state.retries.intake,
            )
            if state.retries.intake >= self.settings.max_intake_retries:
                state.escalation_reasons.append(EscalationReason.RETRY_EXHAUSTED)
                logger.warning("intake_loop_exhausted", claim_id=state.claim_id)
                break
        return state


class OcrRetryLoop:
    """Loop 3: OCR extraction with primary/fallback providers."""

    def __init__(self, tools: ToolRegistry, settings=None) -> None:
        self.tools = tools
        self.settings = settings or get_settings()

    async def run(
        self,
        state: ClaimWorkflowState,
        documents: list[str],
        on_result: Callable | None = None,
    ) -> list[ToolResult]:
        ctx = ToolContext(claim_id=state.claim_id, state=state, on_result=on_result)
        results: list[ToolResult] = []
        for doc in documents:
            ocr_ok = False
            for attempt in range(self.settings.max_ocr_retries):
                provider = "primary" if attempt == 0 else "fallback"
                result = await self.tools.execute(
                    "ocr_extract",
                    {"document_path": doc, "provider": provider},
                    ctx,
                    attempt=attempt + 1,
                )
                results.append(result)
                if result.success and result.data.get("confidence", 0) >= self.settings.ocr_confidence_threshold:
                    ocr_ok = True
                    state.add_audit(
                        WorkflowPhase.DOCUMENT_VERIFICATION,
                        "ocr_loop",
                        "ocr_success",
                        document=doc,
                        provider=provider,
                        confidence=result.data.get("confidence"),
                    )
                    break
                state.retries.ocr += 1
                state.add_audit(
                    WorkflowPhase.DOCUMENT_VERIFICATION,
                    "ocr_loop",
                    "ocr_retry",
                    document=doc,
                    attempt=attempt + 1,
                    confidence=result.data.get("confidence") if result.success else None,
                )
            if not ocr_ok:
                state.add_audit(
                    WorkflowPhase.DOCUMENT_VERIFICATION,
                    "ocr_loop",
                    "ocr_failed",
                    document=doc,
                )
        return results


class FraudReassessmentLoop:
    """Loop 2: fraud reassessment until confidence threshold or max loops."""

    def __init__(self, settings=None) -> None:
        self.settings = settings or get_settings()

    async def run(
        self,
        state: ClaimWorkflowState,
        delegate: DelegateFn,
        apply_output: ApplyFn,
        fallback_fn: Callable[[ClaimWorkflowState], Awaitable[Any]],
        *,
        span=None,
    ) -> ClaimWorkflowState:
        while state.retries.fraud_reassessment < self.settings.max_fraud_reassessment_loops:
            await delegate(
                "fraud_detection",
                state,
                "Assess fraud risk. Use claim_database_search if suspicious.",
                span=span,
                apply_output=apply_output,
                fallback_fn=fallback_fn,
            )
            fraud = state.fraud_detection
            if not fraud:
                break
            if fraud.fraud_risk_score < 0.4:
                logger.info(
                    "fraud_loop_confident",
                    claim_id=state.claim_id,
                    score=fraud.fraud_risk_score,
                )
                break
            state.retries.fraud_reassessment += 1
            if state.fraud_detection:
                state.fraud_detection.reassessment_count = state.retries.fraud_reassessment
            state.add_audit(
                WorkflowPhase.FRAUD_DETECTION,
                "fraud_loop",
                "reassessment",
                attempt=state.retries.fraud_reassessment,
                risk_score=fraud.fraud_risk_score,
            )
            if state.retries.fraud_reassessment >= self.settings.max_fraud_reassessment_loops:
                break
        return state
