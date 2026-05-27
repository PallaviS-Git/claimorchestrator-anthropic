"""Policy lookup tool: GET /policy/{customer_id}."""

from typing import Any

from config.settings import get_settings
from observability.logger import get_logger
from schemas.tool_outputs import PolicyLookupOutput
from tools.base import ToolContext, ToolDefinition, ToolResult
from tools import mocks
from tools.http_client import HttpClientError, request_json

logger = get_logger(__name__)

TOOL_NAME = "policy_lookup"

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "customer_id": {
            "type": "string",
            "description": "Customer identifier to look up active policy details.",
        },
    },
    "required": ["customer_id"],
}


async def handle_policy_lookup(tool_input: dict[str, Any], ctx: ToolContext) -> ToolResult:
    customer_id = tool_input["customer_id"]
    settings = get_settings()
    url = f"{settings.policy_api_url.rstrip('/')}/policy/{customer_id}"

    logger.info("policy_lookup_start", claim_id=ctx.claim_id, customer_id=customer_id)

    if settings.use_mock_apis:
        raw = mocks.mock_policy_lookup(customer_id)
    else:
        try:
            raw = await request_json(
                "GET",
                url,
                max_attempts=1,
                timeout_seconds=settings.tool_timeout_seconds,
                operation="policy_lookup",
            )
            raw.setdefault("customer_id", customer_id)
            raw.setdefault("source", "api")
        except HttpClientError as exc:
            logger.warning(
                "policy_lookup_fallback_mock",
                claim_id=ctx.claim_id,
                error=str(exc),
            )
            raw = mocks.mock_policy_lookup(customer_id)

    output = PolicyLookupOutput.model_validate(raw)
    ctx.state.policy_details = output.model_dump()
    logger.info(
        "policy_lookup_complete",
        claim_id=ctx.claim_id,
        policy_active=output.policy_active,
        coverage_limit=output.coverage_limit,
    )
    return ToolResult(success=True, data=output.model_dump())


def get_tool_definition() -> ToolDefinition:
    return ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Retrieve active policy details for a customer including coverage limit "
            "and deductible. Use before payout estimation."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handle_policy_lookup,
        timeout_seconds=get_settings().tool_timeout_seconds,
        max_attempts=1,
    )
