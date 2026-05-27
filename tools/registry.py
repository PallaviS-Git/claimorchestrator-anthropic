"""Tool registry: Anthropic tool definitions + async execution orchestration."""

import json
import time
from datetime import datetime, timezone
from typing import Any

from anthropic.types import ToolParam

from observability.logger import get_logger
from schemas.workflow_state import ToolResultRecord
from tools.base import ToolContext, ToolDefinition, ToolResult
logger = get_logger(__name__)


class ToolRegistry:
    """
    Registers tool handlers and executes Claude tool_use blocks.
    Handles retries, timeouts, and result recording on workflow state.
    """

    def __init__(self) -> None:
        self._tools: dict[str, ToolDefinition] = {}

    def register(self, tool: ToolDefinition) -> None:
        self._tools[tool.name] = tool

    def get_definitions(self, names: list[str] | None = None) -> list[ToolParam]:
        tools = self._tools.values()
        if names:
            tools = [t for t in tools if t.name in names]
        return [t.to_anthropic_tool() for t in tools]

    def list_names(self) -> list[str]:
        return list(self._tools.keys())

    async def execute(
        self,
        tool_name: str,
        tool_input: dict[str, Any],
        ctx: ToolContext,
        *,
        attempt: int = 1,
    ) -> ToolResult:
        definition = self._tools.get(tool_name)
        if not definition:
            return ToolResult(success=False, error=f"Unknown tool: {tool_name}")

        from workflows.retries import RetryController, RetryPolicy

        policy = RetryPolicy(
            max_attempts=definition.max_attempts,
            timeout_seconds=definition.timeout_seconds,
        )
        controller = RetryController(policy)
        t0 = time.perf_counter()

        async def _run() -> ToolResult:
            return await definition.handler(tool_input, ctx)

        try:
            result = await controller.execute(_run, operation=f"tool:{tool_name}")
        except Exception as exc:
            result = ToolResult(success=False, error=str(exc))

        latency_ms = (time.perf_counter() - t0) * 1000
        record = ToolResultRecord(
            tool_name=tool_name,
            input=tool_input,
            output=result.data if result.success else None,
            error=result.error,
            latency_ms=latency_ms,
            attempt=attempt,
            timestamp=datetime.now(timezone.utc),
        )
        if ctx.on_result:
            await ctx.on_result(record)

        logger.info(
            "tool_executed",
            tool=tool_name,
            success=result.success,
            latency_ms=latency_ms,
            attempt=attempt,
        )
        return result

    async def execute_tool_use_block(
        self,
        tool_use_id: str,
        tool_name: str,
        tool_input: dict[str, Any] | str,
        ctx: ToolContext,
    ) -> dict[str, Any]:
        """Format result for Claude tool_result message."""
        if isinstance(tool_input, str):
            try:
                parsed_input = json.loads(tool_input)
            except json.JSONDecodeError:
                parsed_input = {"raw": tool_input}
        else:
            parsed_input = tool_input

        result = await self.execute(tool_name, parsed_input, ctx)
        content = result.data if result.success else {"error": result.error}
        return {
            "type": "tool_result",
            "tool_use_id": tool_use_id,
            "content": json.dumps(content),
        }


def build_default_registry() -> ToolRegistry:
    """Register all mandatory Claude tools for claim processing."""
    from tools.claim_search import get_tool_definition as claim_search_tool
    from tools.email_notification import get_tool_definition as email_tool
    from tools.fraud_check import get_tool_definition as fraud_tool
    from tools.human_approval import get_tool_definition as human_tool
    from tools.ocr import get_tool_definition as ocr_tool
    from tools.policy_lookup import get_tool_definition as policy_tool

    registry = ToolRegistry()
    for factory in (
        policy_tool,
        fraud_tool,
        ocr_tool,
        claim_search_tool,
        email_tool,
        human_tool,
    ):
        registry.register(factory())
    logger.info("tool_registry_built", tools=registry.list_names())
    return registry
