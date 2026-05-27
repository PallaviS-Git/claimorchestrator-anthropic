"""Workflow and agent execution tracing for observability."""

from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import datetime, timezone
from time import perf_counter
from typing import Any, AsyncIterator

from observability.logger import get_logger

logger = get_logger(__name__)


@dataclass
class AgentSpan:
    agent: str
    phase: str
    claim_id: str
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    ended_at: datetime | None = None
    latency_ms: float = 0.0
    input_tokens: int = 0
    output_tokens: int = 0
    tool_calls: int = 0
    success: bool = True
    error: str | None = None
    metadata: dict[str, Any] = field(default_factory=dict)

    def finish(
        self,
        *,
        success: bool = True,
        error: str | None = None,
        input_tokens: int = 0,
        output_tokens: int = 0,
        tool_calls: int = 0,
        **metadata: Any,
    ) -> None:
        self.ended_at = datetime.now(timezone.utc)
        self.success = success
        self.error = error
        self.input_tokens = input_tokens
        self.output_tokens = output_tokens
        self.tool_calls = tool_calls
        self.metadata.update(metadata)


class WorkflowTracer:
    """Collects spans for a single claim workflow run."""

    def __init__(self, claim_id: str) -> None:
        self.claim_id = claim_id
        self.spans: list[AgentSpan] = []
        self._workflow_start = perf_counter()

    @asynccontextmanager
    async def span(self, agent: str, phase: str) -> AsyncIterator[AgentSpan]:
        s = AgentSpan(agent=agent, phase=phase, claim_id=self.claim_id)
        t0 = perf_counter()
        try:
            yield s
        except Exception as exc:
            s.finish(success=False, error=str(exc), latency_ms=(perf_counter() - t0) * 1000)
            raise
        else:
            s.latency_ms = (perf_counter() - t0) * 1000
            if s.ended_at is None:
                s.finish(latency_ms=s.latency_ms)
        finally:
            self.spans.append(s)
            logger.info(
                "agent_span",
                agent=agent,
                phase=phase,
                latency_ms=s.latency_ms,
                success=s.success,
                input_tokens=s.input_tokens,
                output_tokens=s.output_tokens,
                tool_calls=s.tool_calls,
            )

    def summary(self) -> dict[str, Any]:
        total_ms = (perf_counter() - self._workflow_start) * 1000
        return {
            "claim_id": self.claim_id,
            "total_latency_ms": total_ms,
            "span_count": len(self.spans),
            "total_input_tokens": sum(s.input_tokens for s in self.spans),
            "total_output_tokens": sum(s.output_tokens for s in self.spans),
            "total_tool_calls": sum(s.tool_calls for s in self.spans),
            "spans": [
                {
                    "agent": s.agent,
                    "phase": s.phase,
                    "latency_ms": s.latency_ms,
                    "success": s.success,
                    "error": s.error,
                }
                for s in self.spans
            ],
        }
