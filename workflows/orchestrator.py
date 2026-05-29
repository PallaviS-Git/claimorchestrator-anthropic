"""Complete async claims workflow orchestrator."""

from config.settings import get_settings
from agents.manager import MultiAgentOrchestrationManager
from memory.state_manager import StateManager
from observability.audit import AuditService
from observability.logger import bind_claim_context, get_logger, setup_logging
from observability.tracing import WorkflowTracer
from schemas.claim import ClaimInput, ClaimSubmission
from schemas.workflow_state import (
    ClaimStatus,
    ClaimWorkflowState,
    HumanReviewInput,
    WorkflowPhase,
)
from tools.registry import ToolRegistry, build_default_registry

logger = get_logger(__name__)


class ClaimWorkflowOrchestrator:
    """
    End-to-end insurance claims workflow:
    - Multi-agent Claude orchestration
    - State persistence (SQLite + optional Redis)
    - Audit logs and execution tracing
    - Human escalation and resume
    """

    def __init__(
        self,
        state_manager: StateManager | None = None,
        tool_registry: ToolRegistry | None = None,
        manager: MultiAgentOrchestrationManager | None = None,
    ) -> None:
        self.state = state_manager or StateManager()
        self.tools = tool_registry or build_default_registry()
        self.audit = AuditService(self.state.sqlite_store)
        self.manager = manager or MultiAgentOrchestrationManager(self.tools, self.audit)
        self.settings = get_settings()

    async def initialize(self) -> None:
        setup_logging()
        await self.state.initialize()

    async def shutdown(self) -> None:
        await self.state.shutdown()

    async def start_claim(self, submission: ClaimSubmission) -> ClaimWorkflowState:
        claim = submission.claim
        bind_claim_context(claim.claim_id, phase=WorkflowPhase.INTAKE.value)

        workflow_state = ClaimWorkflowState(
            claim_id=claim.claim_id,
            status=ClaimStatus.IN_PROGRESS,
            phase=WorkflowPhase.INTAKE,
            raw_claim=claim,
            customer_history=submission.customer_history,
            policy_details=submission.policy_details,
        )
        await self.audit.record_event(
            workflow_state,
            WorkflowPhase.INTAKE,
            "orchestrator",
            "claim_started",
            customer_id=claim.customer_id,
        )
        await self.state.create(workflow_state)
        logger.info("workflow_started", claim_id=claim.claim_id)
        return await self.run(workflow_state)

    async def resume_claim(self, claim_id: str) -> ClaimWorkflowState:
        state = await self.state.load(claim_id)
        if not state:
            raise ValueError(f"Claim not found: {claim_id}")
        bind_claim_context(claim_id, phase=state.phase.value)
        return await self.run(state)

    async def submit_human_review(
        self, claim_id: str, review: HumanReviewInput
    ) -> ClaimWorkflowState:
        state = await self.state.load(claim_id)
        if not state:
            raise ValueError(f"Claim not found: {claim_id}")
        state.human_review = review
        state.status = ClaimStatus.IN_PROGRESS
        state.phase = WorkflowPhase.DECISION
        bind_claim_context(claim_id, phase=state.phase.value)
        await self.audit.record_event(
            state,
            WorkflowPhase.HUMAN_REVIEW,
            "orchestrator",
            "human_review_submitted",
            action=review.action.value,
        )
        await self.state.save(state)
        return await self.run(state)

    async def get_audit_log(self, claim_id: str) -> str:
        state = await self.state.load(claim_id)
        if not state:
            raise ValueError(f"Claim not found: {claim_id}")
        return self.audit.build_report(state)

    async def get_trace(self, claim_id: str) -> list[dict]:
        state = await self.state.load(claim_id)
        if not state:
            raise ValueError(f"Claim not found: {claim_id}")
        return state.execution_trace

    async def list_escalations(self, limit: int = 50) -> list[ClaimWorkflowState]:
        return await self.state.list_awaiting_human(limit)

    async def list_claims(
        self,
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
    ) -> list[ClaimWorkflowState]:
        return await self.state.list_claims(limit=limit, offset=offset, status=status)

    async def count_claims(self, status: str | None = None) -> int:
        return await self.state.count_claims(status=status)

    async def run(self, state: ClaimWorkflowState) -> ClaimWorkflowState:
        tracer = WorkflowTracer(state.claim_id)

        while state.phase != WorkflowPhase.DONE:
            bind_claim_context(state.claim_id, phase=state.phase.value)
            logger.info("phase_enter", phase=state.phase.value)

            async with tracer.span("orchestrator", state.phase.value) as span:
                try:
                    state = await self.manager.run_phase(state, span, tracer)
                except Exception as exc:
                    state.status = ClaimStatus.FAILED
                    await self.audit.record_event(
                        state,
                        state.phase,
                        "orchestrator",
                        "phase_failed",
                        error=str(exc),
                    )
                    span.finish(success=False, error=str(exc))
                    await self.state.save(state)
                    raise

            await self.state.save(state)

            if state.status == ClaimStatus.AWAITING_HUMAN:
                logger.info("workflow_paused_human_review", claim_id=state.claim_id)
                break

        if state.phase == WorkflowPhase.DONE:
            state.status = ClaimStatus.COMPLETED
            self.audit.attach_to_communication(state)
            await self.state.save(state)

        trace_summary = tracer.summary()
        state.execution_trace.append(trace_summary)
        await self.audit.persist_trace(state, trace_summary)
        await self.state.save(state)
        logger.info("workflow_finished", claim_id=state.claim_id, trace=trace_summary)
        return state
