"""Fraud check tool: POST /fraud/check with retry and cached-model fallback."""

from typing import Any

from config.settings import get_settings
from observability.logger import get_logger
from schemas.tool_outputs import FraudCheckOutput
from tools.base import ToolContext, ToolDefinition, ToolResult
from tools import mocks
from tools.http_client import HttpClientError, request_json
from workflows.retries import RetryController, RetryPolicy

logger = get_logger(__name__)

TOOL_NAME = "fraud_check"

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "customer_id": {"type": "string", "description": "Customer identifier."},
        "claim_id": {"type": "string", "description": "Current claim identifier."},
        "incident_description": {
            "type": "string",
            "description": "Free-text incident description for pattern analysis.",
        },
        "estimated_damage": {
            "type": "number",
            "description": "Claimed estimated damage amount.",
        },
    },
    "required": ["customer_id", "claim_id"],
}


async def _on_fraud_retry(ctx: ToolContext, attempt: int, exc: Exception) -> None:
    ctx.state.retries.fraud_api = attempt
    logger.warning("fraud_check_retry", claim_id=ctx.claim_id, attempt=attempt, error=str(exc))


async def handle_fraud_check(tool_input: dict[str, Any], ctx: ToolContext) -> ToolResult:
    settings = get_settings()
    customer_id = tool_input["customer_id"]
    claim_id = tool_input["claim_id"]
    incident_description = tool_input.get("incident_description", "")
    estimated_damage = tool_input.get("estimated_damage", 0)

    payload = {
        "customer_id": customer_id,
        "claim_id": claim_id,
        "incident_description": incident_description,
        "estimated_damage": estimated_damage,
    }
    url = f"{settings.fraud_api_url.rstrip('/')}/fraud/check"

    logger.info("fraud_check_start", claim_id=ctx.claim_id, customer_id=customer_id)

    used_cached = False
    if settings.use_mock_apis:
        raw = mocks.mock_fraud_check(customer_id, claim_id, incident_description)
        used_cached = True
    else:

        async def _api_call() -> dict:
            data = await request_json(
                "POST",
                url,
                json_body=payload,
                max_attempts=1,
                timeout_seconds=settings.tool_timeout_seconds,
                operation="fraud_check",
            )
            data.setdefault("source", "api")
            data.setdefault("used_cached_model", False)
            return data

        async def _cached_fallback() -> dict:
            ctx.state.degraded_mode = True
            return mocks.mock_fraud_check(customer_id, claim_id, incident_description)

        try:
            raw = await RetryController(
                RetryPolicy(
                    max_attempts=settings.fraud_api_max_retries,
                    timeout_seconds=settings.tool_timeout_seconds,
                )
            ).execute(
                _api_call,
                operation="fraud_check",
                fallback=_cached_fallback,
                on_retry=_on_fraud_retry,
            )
            used_cached = bool(raw.get("used_cached_model"))
        except Exception as exc:
            logger.warning(
                "fraud_check_fallback_cached_model",
                claim_id=ctx.claim_id,
                error=str(exc),
            )
            ctx.state.degraded_mode = True
            ctx.state.retries.fraud_api += 1
            raw = mocks.mock_fraud_check(customer_id, claim_id, incident_description)
            used_cached = True

    output = FraudCheckOutput(
        risk_score=float(raw.get("risk_score", 0)),
        signals=list(raw.get("signals", [])),
        recommendation=str(raw.get("recommendation", "clear")),
        source=str(raw.get("source", "api")),
        used_cached_model=used_cached or bool(raw.get("used_cached_model")),
    )
    logger.info(
        "fraud_check_complete",
        claim_id=ctx.claim_id,
        risk_score=output.risk_score,
        signals=output.signals,
        used_cached_model=output.used_cached_model,
    )
    return ToolResult(success=True, data=output.model_dump())


def get_tool_definition() -> ToolDefinition:
    return ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Run external fraud risk analysis. Returns risk_score (0-1) and fraud signals. "
            "Falls back to cached model if API is unavailable."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handle_fraud_check,
        timeout_seconds=get_settings().tool_timeout_seconds,
        max_attempts=1,
    )
