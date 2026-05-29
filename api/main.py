"""FastAPI entrypoint for the complete claims workflow."""

from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field

from schemas.claim import ClaimInput, ClaimSubmission
from schemas.workflow_state import ClaimStatus, HumanReviewInput, WorkflowPhase
from workflows.orchestrator import ClaimWorkflowOrchestrator

orch: ClaimWorkflowOrchestrator | None = None


@asynccontextmanager
async def lifespan(app: FastAPI):
    global orch
    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()
    yield
    if orch:
        await orch.shutdown()


app = FastAPI(
    title="Claim Orchestrator (Anthropic)",
    description="Multi-agent insurance claims resolution with Claude tool use",
    version="1.0.0",
    lifespan=lifespan,
)


class HumanReviewRequest(BaseModel):
    action: str = Field(description="approve | reject | escalate")
    comments: str = ""
    override_recommendation: bool = False
    requested_fields: list[str] = Field(default_factory=list)


class ClaimStatusResponse(BaseModel):
    claim_id: str
    status: str
    phase: str
    decision: str | None = None
    escalation_reasons: list[str] = Field(default_factory=list)
    degraded_mode: bool = False


class ClaimListResponse(BaseModel):
    total: int
    limit: int
    offset: int
    claims: list[ClaimStatusResponse]


def _require_orch() -> ClaimWorkflowOrchestrator:
    if orch is None:
        raise HTTPException(503, "Orchestrator not initialized")
    return orch


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@app.post("/claims", response_model=ClaimStatusResponse)
async def submit_claim(claim: ClaimInput) -> ClaimStatusResponse:
    o = _require_orch()
    state = await o.start_claim(ClaimSubmission(claim=claim))
    return _status_response(state)


@app.get("/claims", response_model=ClaimListResponse)
async def list_claims(
    limit: int = 50,
    offset: int = 0,
    status: str | None = None,
) -> ClaimListResponse:
    """List all claims with optional status filter and pagination."""
    o = _require_orch()
    if status:
        try:
            ClaimStatus(status)
        except ValueError as exc:
            raise HTTPException(
                400,
                f"Invalid status: {status}. Use: pending, in_progress, "
                "awaiting_human, completed, failed",
            ) from exc
    total = await o.count_claims(status=status)
    claims = await o.list_claims(limit=limit, offset=offset, status=status)
    return ClaimListResponse(
        total=total,
        limit=limit,
        offset=offset,
        claims=[_status_response(c) for c in claims],
    )


@app.get("/claims/{claim_id}", response_model=ClaimStatusResponse)
async def get_claim(claim_id: str) -> ClaimStatusResponse:
    o = _require_orch()
    state = await o.state.load(claim_id)
    if not state:
        raise HTTPException(404, f"Claim {claim_id} not found")
    return _status_response(state)


@app.post("/claims/{claim_id}/resume", response_model=ClaimStatusResponse)
async def resume_claim(claim_id: str) -> ClaimStatusResponse:
    o = _require_orch()
    try:
        state = await o.resume_claim(claim_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _status_response(state)


@app.post("/claims/{claim_id}/human-review", response_model=ClaimStatusResponse)
async def human_review(claim_id: str, body: HumanReviewRequest) -> ClaimStatusResponse:
    o = _require_orch()
    from schemas.workflow_state import FinalDecision

    try:
        action = FinalDecision(body.action)
    except ValueError as exc:
        raise HTTPException(400, f"Invalid action: {body.action}") from exc
    review = HumanReviewInput(
        action=action,
        comments=body.comments,
        override_recommendation=body.override_recommendation,
        requested_fields=body.requested_fields,
    )
    try:
        state = await o.submit_human_review(claim_id, review)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return _status_response(state)


@app.get("/claims/{claim_id}/audit")
async def get_audit(claim_id: str) -> dict[str, str]:
    o = _require_orch()
    try:
        log = await o.get_audit_log(claim_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"claim_id": claim_id, "audit_log": log}


@app.get("/claims/{claim_id}/trace")
async def get_trace(claim_id: str) -> dict[str, Any]:
    o = _require_orch()
    try:
        traces = await o.get_trace(claim_id)
    except ValueError as exc:
        raise HTTPException(404, str(exc)) from exc
    return {"claim_id": claim_id, "execution_trace": traces}


@app.get("/escalations")
async def list_escalations(limit: int = 50) -> list[ClaimStatusResponse]:
    o = _require_orch()
    claims = await o.list_escalations(limit)
    return [_status_response(c) for c in claims]


def _status_response(state) -> ClaimStatusResponse:
    return ClaimStatusResponse(
        claim_id=state.claim_id,
        status=state.status.value,
        phase=state.phase.value,
        decision=state.decision.final_decision if state.decision else None,
        escalation_reasons=[r.value for r in state.escalation_reasons],
        degraded_mode=state.degraded_mode,
    )
