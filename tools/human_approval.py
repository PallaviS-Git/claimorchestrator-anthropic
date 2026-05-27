"""Human approval tool: manual override, approve, reject, request more info."""

from typing import Any

from config.settings import get_settings
from observability.logger import get_logger
from schemas.workflow_state import ClaimStatus, FinalDecision, HumanReviewInput, WorkflowPhase
from tools.base import ToolContext, ToolDefinition, ToolResult

logger = get_logger(__name__)

TOOL_NAME = "human_approval"

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "action": {
            "type": "string",
            "enum": ["pending", "approve", "reject", "escalate", "request_info"],
            "description": "Human decision or pending escalation queue.",
        },
        "comments": {"type": "string", "description": "Adjuster notes."},
        "override_recommendation": {
            "type": "boolean",
            "description": "True if human overrides AI recommendation.",
            "default": False,
        },
        "requested_fields": {
            "type": "array",
            "items": {"type": "string"},
            "description": "Fields to request from customer when action=request_info.",
        },
    },
    "required": ["action"],
}


async def handle_human_approval(tool_input: dict[str, Any], ctx: ToolContext) -> ToolResult:
    action = tool_input["action"]
    comments = tool_input.get("comments", "")
    override = bool(tool_input.get("override_recommendation", False))
    requested = list(tool_input.get("requested_fields", []))

    logger.info(
        "human_approval",
        claim_id=ctx.claim_id,
        action=action,
        override=override,
    )

    if action == "pending":
        ctx.state.status = ClaimStatus.AWAITING_HUMAN
        ctx.state.phase = WorkflowPhase.HUMAN_REVIEW
        ctx.state.add_audit(
            WorkflowPhase.HUMAN_REVIEW,
            "human_approval",
            "queued_for_review",
            comments=comments,
        )
        return ToolResult(
            success=True,
            data={
                "claim_id": ctx.claim_id,
                "status": "awaiting_human",
                "queued": True,
                "comments": comments,
            },
        )

    if action == "request_info":
        ctx.state.human_review = HumanReviewInput(
            action=FinalDecision.ESCALATE,
            comments=comments or "Additional information requested",
            override_recommendation=override,
            requested_fields=requested,
        )
        ctx.state.status = ClaimStatus.AWAITING_HUMAN
        return ToolResult(
            success=True,
            data={"claim_id": ctx.claim_id, "action": "request_info", "requested_fields": requested},
        )

    try:
        decision_action = FinalDecision(action)
    except ValueError:
        return ToolResult(success=False, error=f"Invalid action: {action}")

    ctx.state.human_review = HumanReviewInput(
        action=decision_action,
        comments=comments,
        override_recommendation=override,
        requested_fields=requested,
    )
    ctx.state.add_audit(
        WorkflowPhase.HUMAN_REVIEW,
        "human_approval",
        "human_decision_recorded",
        action=action,
        comments=comments,
        override=override,
    )
    return ToolResult(
        success=True,
        data={
            "claim_id": ctx.claim_id,
            "action": action,
            "recorded": True,
            "override_recommendation": override,
        },
    )


def get_tool_definition() -> ToolDefinition:
    return ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Record human adjuster decision: approve, reject, escalate, request more info, "
            "or queue claim as pending for review."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handle_human_approval,
        timeout_seconds=get_settings().tool_timeout_seconds,
        max_attempts=1,
    )
