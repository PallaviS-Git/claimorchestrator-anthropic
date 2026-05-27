"""Claim database search: semantic-style duplicate detection and history."""

from typing import Any

from config.settings import get_settings
from observability.logger import get_logger
from schemas.tool_outputs import ClaimSearchOutput
from tools.base import ToolContext, ToolDefinition, ToolResult
from tools import mocks
from tools.http_client import HttpClientError, request_json

logger = get_logger(__name__)

TOOL_NAME = "claim_database_search"

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "query": {
            "type": "string",
            "description": "Search query — incident description or keywords.",
        },
        "customer_id": {
            "type": "string",
            "description": "Optional filter to limit search to one customer.",
        },
        "duplicate_check": {
            "type": "boolean",
            "description": "When true, flag likely duplicate claims.",
            "default": False,
        },
    },
    "required": ["query"],
}


async def handle_claim_search(tool_input: dict[str, Any], ctx: ToolContext) -> ToolResult:
    settings = get_settings()
    query = tool_input["query"]
    customer_id = tool_input.get("customer_id")
    duplicate_check = bool(tool_input.get("duplicate_check", False))

    logger.info(
        "claim_search_start",
        claim_id=ctx.claim_id,
        query=query[:80],
        duplicate_check=duplicate_check,
    )

    url = f"{settings.policy_api_url.rstrip('/')}/claims/search"
    payload = {
        "query": query,
        "customer_id": customer_id,
        "duplicate_check": duplicate_check,
    }

    if settings.use_mock_apis:
        raw = mocks.mock_claim_search(query, customer_id, duplicate_check=duplicate_check)
    else:
        try:
            raw = await request_json(
                "POST",
                url,
                json_body=payload,
                max_attempts=1,
                timeout_seconds=settings.tool_timeout_seconds,
                operation="claim_database_search",
            )
        except HttpClientError as exc:
            logger.warning("claim_search_fallback_mock", claim_id=ctx.claim_id, error=str(exc))
            raw = mocks.mock_claim_search(query, customer_id, duplicate_check=duplicate_check)

    output = ClaimSearchOutput.model_validate(raw)
    logger.info(
        "claim_search_complete",
        claim_id=ctx.claim_id,
        match_count=len(output.matches),
        duplicate_detected=output.duplicate_detected,
    )
    return ToolResult(success=True, data=output.model_dump())


def get_tool_definition() -> ToolDefinition:
    return ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Search historical claims for semantic matches, duplicate detection, "
            "and aggregate payout history."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handle_claim_search,
        timeout_seconds=get_settings().tool_timeout_seconds,
        max_attempts=1,
    )
