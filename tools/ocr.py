"""OCR tool: extract text from PDF/image with primary/fallback providers."""

from typing import Any

from config.settings import get_settings
from observability.logger import get_logger
from schemas.tool_outputs import OcrOutput
from tools.base import ToolContext, ToolDefinition, ToolResult
from tools import mocks
from tools.http_client import HttpClientError, request_json
from workflows.retries import RetryController, RetryPolicy

logger = get_logger(__name__)

TOOL_NAME = "ocr_extract"

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "document_path": {
            "type": "string",
            "description": "Path or filename of the document (PDF or image).",
        },
        "provider": {
            "type": "string",
            "enum": ["primary", "fallback"],
            "description": "OCR provider. Use fallback after low-confidence primary result.",
        },
    },
    "required": ["document_path"],
}


async def _ocr_via_api(document_path: str, provider: str) -> dict[str, Any]:
    settings = get_settings()
    url = f"{settings.ocr_api_url.rstrip('/')}/ocr/extract"
    return await request_json(
        "POST",
        url,
        json_body={"document_path": document_path, "provider": provider},
        max_attempts=1,
        timeout_seconds=settings.tool_timeout_seconds,
        operation=f"ocr_{provider}",
    )


async def handle_ocr(tool_input: dict[str, Any], ctx: ToolContext) -> ToolResult:
    settings = get_settings()
    document_path = tool_input["document_path"]
    provider = tool_input.get("provider", "primary")

    logger.info(
        "ocr_start",
        claim_id=ctx.claim_id,
        document_path=document_path,
        provider=provider,
    )

    async def _primary() -> dict[str, Any]:
        try:
            return await _ocr_via_api(document_path, provider)
        except HttpClientError:
            return mocks.mock_ocr(document_path, provider)

    policy = RetryPolicy(
        max_attempts=settings.max_ocr_retries,
        timeout_seconds=settings.tool_timeout_seconds,
    )

    async def _fallback() -> dict[str, Any]:
        logger.info("ocr_fallback_provider", claim_id=ctx.claim_id, document=document_path)
        try:
            return await _ocr_via_api(document_path, "fallback")
        except HttpClientError:
            return mocks.mock_ocr(document_path, "fallback")

    controller = RetryController(policy)
    try:
        raw = await controller.execute(
            _primary,
            operation="ocr_extract",
            fallback=_fallback,
            on_retry=lambda attempt, exc: _log_ocr_retry(ctx, attempt, exc),
        )
    except Exception as exc:
        ctx.state.retries.ocr += 1
        logger.error("ocr_failed", claim_id=ctx.claim_id, error=str(exc))
        return ToolResult(success=False, error=str(exc))

    output = OcrOutput.model_validate({**raw, "document_path": document_path, "provider": provider})
    if output.confidence < settings.ocr_confidence_threshold:
        ctx.state.retries.ocr += 1
        logger.warning(
            "ocr_low_confidence",
            claim_id=ctx.claim_id,
            confidence=output.confidence,
            threshold=settings.ocr_confidence_threshold,
        )

    logger.info(
        "ocr_complete",
        claim_id=ctx.claim_id,
        confidence=output.confidence,
        provider=output.provider,
        text_length=len(output.extracted_text),
    )
    return ToolResult(success=True, data=output.model_dump())


async def _log_ocr_retry(ctx: ToolContext, attempt: int, exc: Exception) -> None:
    ctx.state.retries.ocr = attempt
    logger.warning("ocr_retry", claim_id=ctx.claim_id, attempt=attempt, error=str(exc))


def get_tool_definition() -> ToolDefinition:
    return ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Extract text from uploaded claim documents (PDF or image). "
            "Set provider=fallback when primary OCR confidence is low."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handle_ocr,
        timeout_seconds=get_settings().tool_timeout_seconds,
        max_attempts=get_settings().max_ocr_retries,
    )
