"""Tool abstraction layer for Claude tool use."""

from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from anthropic.types import ToolParam

from schemas.workflow_state import ClaimWorkflowState, ToolResultRecord


@dataclass
class ToolContext:
    """Runtime context passed to every tool handler."""

    claim_id: str
    state: ClaimWorkflowState
    on_result: Callable[[ToolResultRecord], Awaitable[None]] | None = None


@dataclass
class ToolResult:
    success: bool
    data: dict[str, Any] = field(default_factory=dict)
    error: str | None = None


ToolHandler = Callable[[dict[str, Any], ToolContext], Awaitable[ToolResult]]


@dataclass
class ToolDefinition:
    name: str
    description: str
    input_schema: dict[str, Any]
    handler: ToolHandler
    timeout_seconds: float = 5.0
    max_attempts: int = 3

    def to_anthropic_tool(self) -> ToolParam:
        return ToolParam(
            name=self.name,
            description=self.description,
            input_schema=self.input_schema,
        )
