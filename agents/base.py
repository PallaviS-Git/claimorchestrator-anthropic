"""Base agent: Anthropic SDK multi-turn loop with Claude tool use."""

import json
from dataclasses import dataclass, field
from typing import Any

import anthropic
from anthropic.types import Message, MessageParam, ToolParam

from config.settings import get_settings
from observability.logger import get_logger, log_prompt
from observability.tracing import AgentSpan
from schemas.workflow_state import ClaimWorkflowState
from tools.registry import ToolRegistry

logger = get_logger(__name__)


@dataclass
class AgentConfig:
    name: str
    system_prompt: str
    tool_names: list[str] = field(default_factory=list)
    max_turns: int = 10
    max_tokens: int = 4096
    model: str | None = None


@dataclass
class AgentRunResult:
    structured_output: dict[str, Any]
    raw_text: str = ""
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    model: str = ""
    degraded: bool = False


class BaseAgent:
    """
    Runs a Claude agent loop:
    1. Send messages + tools
    2. On tool_use -> execute via ToolRegistry -> feed tool_result
    3. Repeat until end_turn or max_turns
    4. Parse structured JSON from final assistant text
    """

    def __init__(
        self,
        config: AgentConfig,
        tool_registry: ToolRegistry,
        client: anthropic.AsyncAnthropic | None = None,
    ) -> None:
        self.config = config
        self.tools = tool_registry
        settings = get_settings()
        self._client = client or anthropic.AsyncAnthropic(api_key=settings.anthropic_api_key)
        self._primary_model = config.model or settings.anthropic_model
        self._fallback_model = settings.anthropic_fallback_model

    def _tools_for_agent(self) -> list[ToolParam]:
        return self.tools.get_definitions(self.config.tool_names or None)

    async def run(
        self,
        user_message: str,
        state: ClaimWorkflowState,
        *,
        span: AgentSpan | None = None,
        extra_context: dict[str, Any] | None = None,
    ) -> AgentRunResult:
        from tools.base import ToolContext

        async def _on_tool_result(record) -> None:
            state.tool_results.append(record)

        ctx = ToolContext(
            claim_id=state.claim_id,
            state=state,
            on_result=_on_tool_result,
        )
        if extra_context:
            user_message = f"{user_message}\n\n<context>\n{json.dumps(extra_context)}\n</context>"

        log_prompt(logger, self.config.name, user_message)
        messages: list[MessageParam] = [{"role": "user", "content": user_message}]
        tools = self._tools_for_agent()

        total_input = 0
        total_output = 0
        tool_call_count = 0
        degraded = False
        model = self._primary_model

        for turn in range(self.config.max_turns):
            try:
                response: Message = await self._client.messages.create(
                    model=model,
                    max_tokens=self.config.max_tokens,
                    system=self.config.system_prompt,
                    tools=tools if tools else anthropic.NOT_GIVEN,
                    messages=messages,
                )
            except anthropic.APIError as exc:
                if model == self._primary_model:
                    logger.warning(
                        "llm_fallback",
                        agent=self.config.name,
                        error=str(exc),
                    )
                    model = self._fallback_model
                    degraded = True
                    response = await self._client.messages.create(
                        model=model,
                        max_tokens=self.config.max_tokens,
                        system=self.config.system_prompt,
                        tools=tools if tools else anthropic.NOT_GIVEN,
                        messages=messages,
                    )
                else:
                    raise

            if response.usage:
                total_input += response.usage.input_tokens
                total_output += response.usage.output_tokens

            if response.stop_reason == "end_turn":
                text = self._extract_text(response)
                structured = self._parse_structured_output(text)
                if span:
                    span.finish(
                        input_tokens=total_input,
                        output_tokens=total_output,
                        tool_calls=tool_call_count,
                        degraded=degraded,
                    )
                return AgentRunResult(
                    structured_output=structured,
                    raw_text=text,
                    input_tokens=total_input,
                    output_tokens=total_output,
                    tool_calls=tool_call_count,
                    model=model,
                    degraded=degraded,
                )

            if response.stop_reason == "tool_use":
                messages.append({"role": "assistant", "content": response.content})
                tool_results = []
                for block in response.content:
                    if block.type != "tool_use":
                        continue
                    tool_call_count += 1
                    tool_result = await self.tools.execute_tool_use_block(
                        block.id,
                        block.name,
                        block.input,
                        ctx,
                    )
                    tool_results.append(tool_result)
                messages.append({"role": "user", "content": tool_results})
                continue

            text = self._extract_text(response)
            structured = self._parse_structured_output(text)
            if span:
                span.finish(
                    input_tokens=total_input,
                    output_tokens=total_output,
                    tool_calls=tool_call_count,
                )
            return AgentRunResult(
                structured_output=structured,
                raw_text=text,
                input_tokens=total_input,
                output_tokens=total_output,
                tool_calls=tool_call_count,
                model=model,
                degraded=degraded,
            )

        raise RuntimeError(f"{self.config.name} exceeded max_turns={self.config.max_turns}")

    @staticmethod
    def _extract_text(response: Message) -> str:
        parts = [b.text for b in response.content if hasattr(b, "text") and b.type == "text"]
        return "\n".join(parts)

    @staticmethod
    def _parse_structured_output(text: str) -> dict[str, Any]:
        text = text.strip()
        if text.startswith("```"):
            lines = text.split("\n")
            text = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        try:
            return json.loads(text)
        except json.JSONDecodeError:
            start = text.find("{")
            end = text.rfind("}")
            if start >= 0 and end > start:
                return json.loads(text[start : end + 1])
            return {"raw_response": text}
