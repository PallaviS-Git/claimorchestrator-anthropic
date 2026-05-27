"""Email notification tool: customer emails and escalation alerts."""

from typing import Any

from config.settings import get_settings
from observability.logger import get_logger
from schemas.tool_outputs import EmailNotificationOutput
from tools.base import ToolContext, ToolDefinition, ToolResult
from tools import mocks
from tools.http_client import HttpClientError, request_json

logger = get_logger(__name__)

TOOL_NAME = "email_notification"

INPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "recipient": {
            "type": "string",
            "description": "Email address of the recipient.",
        },
        "subject": {"type": "string", "description": "Email subject line."},
        "body": {"type": "string", "description": "Plain-text email body."},
        "escalation_alert": {
            "type": "boolean",
            "description": "If true, send internal escalation alert to adjusters.",
            "default": False,
        },
    },
    "required": ["recipient", "subject", "body"],
}


async def handle_email_notification(
    tool_input: dict[str, Any], ctx: ToolContext
) -> ToolResult:
    settings = get_settings()
    recipient = tool_input["recipient"]
    subject = tool_input["subject"]
    body = tool_input["body"]
    escalation_alert = bool(tool_input.get("escalation_alert", False))

    logger.info(
        "email_start",
        claim_id=ctx.claim_id,
        recipient=recipient,
        escalation_alert=escalation_alert,
    )

    url = f"{settings.policy_api_url.rstrip('/')}/notifications/email"
    payload = {
        "recipient": recipient,
        "subject": subject,
        "body": body,
        "claim_id": ctx.claim_id,
        "escalation_alert": escalation_alert,
    }

    if settings.use_mock_apis:
        raw = mocks.mock_send_email(
            recipient, subject, body, escalation_alert=escalation_alert
        )
    else:
        try:
            raw = await request_json(
                "POST",
                url,
                json_body=payload,
                max_attempts=1,
                timeout_seconds=settings.tool_timeout_seconds,
                operation="email_notification",
            )
        except HttpClientError as exc:
            logger.warning("email_fallback_mock", claim_id=ctx.claim_id, error=str(exc))
            raw = mocks.mock_send_email(
                recipient, subject, body, escalation_alert=escalation_alert
            )

    output = EmailNotificationOutput.model_validate(raw)
    logger.info(
        "email_complete",
        claim_id=ctx.claim_id,
        message_id=output.message_id,
        sent=output.sent,
    )
    return ToolResult(success=True, data=output.model_dump())


def get_tool_definition() -> ToolDefinition:
    return ToolDefinition(
        name=TOOL_NAME,
        description=(
            "Send customer notification emails or internal escalation alerts to adjusters."
        ),
        input_schema=INPUT_SCHEMA,
        handler=handle_email_notification,
        timeout_seconds=get_settings().tool_timeout_seconds,
        max_attempts=1,
    )
