"""Multi-agent orchestration manager: complete claims workflow."""

from typing import Any, Awaitable, Callable

from config.settings import get_settings
from observability.audit import AuditService
from observability.logger import get_logger
from observability.tracing import AgentSpan, WorkflowTracer
from agents.base import AgentRunResult, BaseAgent
from agents.context import AgentContextBuilder
from agents.fallback import AgentFallback
from agents.specialists import build_specialist_agents
from schemas.agent_outputs import (
    CommunicationOutput,
    DecisionOutput,
    DocumentVerificationOutput,
    FraudDetectionOutput,
    IntakeOutput,
    PayoutEstimationOutput,
)
from schemas.workflow_state import (
    ClaimStatus,
    ClaimWorkflowState,
    EscalationReason,
    WorkflowPhase,
)
from tools.base import ToolContext
from tools.registry import ToolRegistry
from workflows.escalation import (
    apply_escalation,
    evaluate_escalation,
    resume_after_human,
    should_escalate_from_decision,
)
from workflows.loops import FraudReassessmentLoop, IntakeLoop, OcrRetryLoop
from workflows.retries import RetryController, RetryExhaustedError, RetryPolicy

logger = get_logger(__name__)

PhaseHandler = Callable[
    [ClaimWorkflowState, AgentSpan | None, WorkflowTracer | None],
    Awaitable[ClaimWorkflowState],
]


class MultiAgentOrchestrationManager:
    """
    Complete Anthropic insurance claims workflow:
    - Six specialist agents with Claude tool use
    - Mandatory loops (intake, OCR, fraud reassessment)
    - Retries, fallbacks, human escalation
    - Audit logging and execution tracing
    """

    def __init__(
        self,
        tool_registry: ToolRegistry,
        audit: AuditService | None = None,
    ) -> None:
        self.tools = tool_registry
        self.settings = get_settings()
        self.agents = build_specialist_agents(tool_registry)
        self.fallback = AgentFallback(tool_registry)
        self.audit = audit or AuditService()
        self.intake_loop = IntakeLoop(self.settings)
        self.ocr_loop = OcrRetryLoop(tool_registry, self.settings)
        self.fraud_loop = FraudReassessmentLoop(self.settings)
        self._handlers: dict[WorkflowPhase, PhaseHandler] = {
            WorkflowPhase.INTAKE: self._phase_intake,
            WorkflowPhase.DOCUMENT_VERIFICATION: self._phase_document_verification,
            WorkflowPhase.FRAUD_DETECTION: self._phase_fraud_detection,
            WorkflowPhase.PAYOUT_ESTIMATION: self._phase_payout_estimation,
            WorkflowPhase.DECISION: self._phase_decision,
            WorkflowPhase.COMMUNICATION: self._phase_communication,
            WorkflowPhase.HUMAN_REVIEW: self._phase_human_review,
        }

    async def run_phase(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None = None,
        tracer: WorkflowTracer | None = None,
    ) -> ClaimWorkflowState:
        handler = self._handlers.get(state.phase)
        if not handler:
            logger.warning("unknown_phase", phase=state.phase.value)
            return state
        return await handler(state, span, tracer)

    async def _queue_human_review(
        self, state: ClaimWorkflowState, reasons: list[EscalationReason], comments: str = ""
    ) -> None:
        ctx = ToolContext(claim_id=state.claim_id, state=state)
        await self.tools.execute(
            "human_approval",
            {
                "action": "pending",
                "comments": comments or f"Escalation: {[r.value for r in reasons]}",
            },
            ctx,
        )
        apply_escalation(state, reasons)
        await self.audit.record_event(
            state,
            WorkflowPhase.HUMAN_REVIEW,
            "human_approval",
            "escalation_queued",
            reasons=[r.value for r in reasons],
        )

    async def delegate(
        self,
        agent_name: str,
        state: ClaimWorkflowState,
        task: str,
        *,
        span: AgentSpan | None = None,
        tracer: WorkflowTracer | None = None,
        apply_output: Callable[[ClaimWorkflowState, dict[str, Any]], None] | None = None,
        fallback_fn: Callable[[ClaimWorkflowState], Awaitable[Any]] | None = None,
    ) -> AgentRunResult | None:
        context = AgentContextBuilder.for_phase(state, state.phase)
        message = AgentContextBuilder.reasoning_envelope(task, context)
        child_span: AgentSpan | None = None

        if tracer:
            async with tracer.span(agent_name, state.phase.value) as cs:
                child_span = cs
                return await self._delegate_inner(
                    agent_name,
                    state,
                    message,
                    context,
                    span=span or child_span,
                    apply_output=apply_output,
                    fallback_fn=fallback_fn,
                )
        return await self._delegate_inner(
            agent_name,
            state,
            message,
            context,
            span=span,
            apply_output=apply_output,
            fallback_fn=fallback_fn,
        )

    async def _delegate_inner(
        self,
        agent_name: str,
        state: ClaimWorkflowState,
        message: str,
        context: dict[str, Any],
        *,
        span: AgentSpan | None = None,
        apply_output: Callable[[ClaimWorkflowState, dict[str, Any]], None] | None = None,
        fallback_fn: Callable[[ClaimWorkflowState], Awaitable[Any]] | None = None,
    ) -> AgentRunResult | None:
        if self.settings.use_mock_agents or not self.settings.anthropic_api_key:
            logger.info("agent_delegation_mock", agent=agent_name, claim_id=state.claim_id)
            if fallback_fn:
                output = await fallback_fn(state)
                data = output.model_dump() if hasattr(output, "model_dump") else output
                if apply_output:
                    apply_output(state, data)
                await self.audit.record_event(
                    state,
                    state.phase,
                    agent_name,
                    "fallback_executed",
                    reasoning=data.get("notes") or data.get("reasoning", "rule-based"),
                )
                if span:
                    span.finish(degraded=True)
                return AgentRunResult(structured_output=data, degraded=True)
            return None

        agent = self.agents.get(agent_name)
        if not agent:
            raise ValueError(f"Unknown agent: {agent_name}")

        async def _run_agent() -> AgentRunResult:
            return await agent.run(message, state, span=span, extra_context=context)

        async def _fallback() -> AgentRunResult:
            if not fallback_fn:
                raise RetryExhaustedError(f"No fallback for {agent_name}")
            output = await fallback_fn(state)
            data = output.model_dump() if hasattr(output, "model_dump") else dict(output)
            return AgentRunResult(structured_output=data, degraded=True)

        policy = RetryPolicy(max_attempts=2, timeout_seconds=120.0)
        try:
            result = await RetryController(policy).execute(
                _run_agent,
                operation=f"agent:{agent_name}",
                fallback=_fallback if fallback_fn else None,
            )
        except RetryExhaustedError:
            result = await _fallback() if fallback_fn else None
            if result is None:
                raise

        if result is None:
            return None

        data = result.structured_output
        if apply_output:
            apply_output(state, data)
        state.model_used = result.model or state.model_used
        if result.degraded:
            state.degraded_mode = True

        if span:
            span.finish(
                input_tokens=result.input_tokens,
                output_tokens=result.output_tokens,
                tool_calls=result.tool_calls,
                degraded=result.degraded,
            )

        await self.audit.record_event(
            state,
            state.phase,
            agent_name,
            "agent_completed",
            reasoning=data.get("reasoning", ""),
            degraded=result.degraded,
            input_tokens=result.input_tokens,
            output_tokens=result.output_tokens,
        )
        return result

    async def _phase_intake(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None,
        tracer: WorkflowTracer | None,
    ) -> ClaimWorkflowState:

        def _apply(s: ClaimWorkflowState, data: dict[str, Any]) -> None:
            s.intake = IntakeOutput.model_validate(data)

        await self.intake_loop.run(
            state,
            lambda *a, **kw: self.delegate(*a, **kw, tracer=tracer),
            _apply,
            self.fallback.intake,
            span=span,
        )
        state.phase = WorkflowPhase.DOCUMENT_VERIFICATION
        return state

    async def _phase_document_verification(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None,
        tracer: WorkflowTracer | None,
    ) -> ClaimWorkflowState:
        claim = state.normalized_claim or state.raw_claim
        if claim and claim.documents:
            await self.ocr_loop.run(
                state,
                claim.documents,
                on_result=self._tool_result_callback(state),
            )

        def _apply(s: ClaimWorkflowState, data: dict[str, Any]) -> None:
            s.document_verification = DocumentVerificationOutput.model_validate(data)

        await self.delegate(
            "document_verification",
            state,
            "Verify all documents using OCR results in tool_results.",
            span=span,
            tracer=tracer,
            apply_output=_apply,
            fallback_fn=self.fallback.document_verification,
        )

        reasons = evaluate_escalation(state)
        if state.retries.ocr >= self.settings.max_ocr_retries:
            reasons.append(EscalationReason.RETRY_EXHAUSTED)
        if EscalationReason.LOW_DOC_AUTHENTICITY in reasons and state.retries.ocr >= self.settings.max_ocr_retries:
            await self._queue_human_review(state, list(dict.fromkeys(reasons)))
            return state
        state.phase = WorkflowPhase.FRAUD_DETECTION
        return state

    async def _phase_fraud_detection(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None,
        tracer: WorkflowTracer | None,
    ) -> ClaimWorkflowState:

        def _apply(s: ClaimWorkflowState, data: dict[str, Any]) -> None:
            s.fraud_detection = FraudDetectionOutput.model_validate(data)

        await self.fraud_loop.run(
            state,
            lambda *a, **kw: self.delegate(*a, **kw, tracer=tracer),
            _apply,
            self.fallback.fraud_detection,
            span=span,
        )

        if state.fraud_detection and state.fraud_detection.fraud_risk_score >= self.settings.fraud_escalate_min:
            await self._queue_human_review(state, [EscalationReason.HIGH_FRAUD_RISK])
            return state
        state.phase = WorkflowPhase.PAYOUT_ESTIMATION
        return state

    async def _phase_payout_estimation(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None,
        tracer: WorkflowTracer | None,
    ) -> ClaimWorkflowState:

        def _apply(s: ClaimWorkflowState, data: dict[str, Any]) -> None:
            s.payout_estimation = PayoutEstimationOutput.model_validate(data)

        await self.delegate(
            "payout_estimation",
            state,
            "Estimate payout using policy limits and deductible.",
            span=span,
            tracer=tracer,
            apply_output=_apply,
            fallback_fn=self.fallback.payout_estimation,
        )
        reasons = evaluate_escalation(state)
        if EscalationReason.LARGE_PAYOUT in reasons:
            await self._queue_human_review(state, [EscalationReason.LARGE_PAYOUT])
            return state
        state.phase = WorkflowPhase.DECISION
        return state

    async def _phase_decision(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None,
        tracer: WorkflowTracer | None,
    ) -> ClaimWorkflowState:
        if state.human_review:
            state = resume_after_human(state)

        def _apply(s: ClaimWorkflowState, data: dict[str, Any]) -> None:
            s.decision = DecisionOutput.model_validate(data)

        await self.delegate(
            "decision",
            state,
            "Make final approve/reject/escalate decision from all prior outputs.",
            span=span,
            tracer=tracer,
            apply_output=_apply,
            fallback_fn=self._fallback_decision,
        )

        if should_escalate_from_decision(state):
            reasons = evaluate_escalation(state)
            if state.decision and state.decision.escalation_reasons:
                for r in state.decision.escalation_reasons:
                    try:
                        reasons.append(EscalationReason(r))
                    except ValueError:
                        pass
            await self._queue_human_review(
                state, list(dict.fromkeys(reasons)) or [EscalationReason.LOW_CONFIDENCE]
            )
            return state
        state.phase = WorkflowPhase.COMMUNICATION
        return state

    async def _phase_communication(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None,
        tracer: WorkflowTracer | None,
    ) -> ClaimWorkflowState:

        def _apply(s: ClaimWorkflowState, data: dict[str, Any]) -> None:
            s.communication = CommunicationOutput.model_validate(data)

        await self.delegate(
            "communication",
            state,
            "Generate customer message and adjuster summary.",
            span=span,
            tracer=tracer,
            apply_output=_apply,
            fallback_fn=self.fallback.communication,
        )
        self.audit.attach_to_communication(state)
        state.phase = WorkflowPhase.DONE
        return state

    async def _phase_human_review(
        self,
        state: ClaimWorkflowState,
        span: AgentSpan | None,
        tracer: WorkflowTracer | None,
    ) -> ClaimWorkflowState:
        state.status = ClaimStatus.AWAITING_HUMAN
        return state

    async def _fallback_decision(self, state: ClaimWorkflowState) -> DecisionOutput:
        return self.fallback.decision(state)

    def _tool_result_callback(self, state: ClaimWorkflowState):
        async def _record(record) -> None:
            state.tool_results.append(record)

        return _record
