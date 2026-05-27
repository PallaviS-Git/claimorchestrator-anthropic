"""Audit log persistence and final report generation."""

import json
from datetime import datetime, timezone
from typing import Any

from memory.sqlite_store import SQLiteStateStore
from observability.logger import get_logger
from schemas.workflow_state import AuditEntry, ClaimWorkflowState, WorkflowPhase

logger = get_logger(__name__)


class AuditService:
    """Persists audit events and builds human-readable execution logs."""

    def __init__(self, sqlite: SQLiteStateStore | None = None) -> None:
        if sqlite:
            self._sqlite = sqlite
        else:
            from config.settings import get_settings

            self._sqlite = SQLiteStateStore(get_settings().sqlite_path)
        self._initialized = False

    async def _ensure_db(self) -> None:
        if not self._initialized:
            await self._sqlite.initialize()
            self._initialized = True

    async def record(self, state: ClaimWorkflowState, entry: AuditEntry) -> None:
        await self._ensure_db()
        await self._sqlite.append_audit(
            state.claim_id,
            {
                "timestamp": entry.timestamp.isoformat(),
                "phase": entry.phase.value,
                "agent": entry.agent,
                "event": entry.event,
                "detail": entry.detail,
            },
        )

    async def record_event(
        self,
        state: ClaimWorkflowState,
        phase: WorkflowPhase,
        agent: str,
        event: str,
        **detail: Any,
    ) -> None:
        state.add_audit(phase, agent, event, **detail)
        if state.audit_trail:
            await self.record(state, state.audit_trail[-1])

    async def persist_trace(self, state: ClaimWorkflowState, trace: dict[str, Any]) -> None:
        state.execution_trace.append(
            {"recorded_at": datetime.now(timezone.utc).isoformat(), **trace}
        )
        await self.record_event(
            state,
            state.phase,
            "orchestrator",
            "execution_trace",
            trace=trace,
        )

    def build_report(self, state: ClaimWorkflowState) -> str:
        lines = [
            f"=== Claim Audit Log: {state.claim_id} ===",
            f"Status: {state.status.value} | Phase: {state.phase.value}",
            f"Created: {state.created_at.isoformat()} | Updated: {state.updated_at.isoformat()}",
            "",
            "--- Agent & Tool Events ---",
        ]
        for entry in state.audit_trail:
            detail = json.dumps(entry.detail, default=str) if entry.detail else ""
            lines.append(
                f"[{entry.timestamp.isoformat()}] {entry.phase.value}/{entry.agent}: "
                f"{entry.event} {detail}"
            )
        if state.tool_results:
            lines.append("")
            lines.append("--- Tool Executions ---")
            for tr in state.tool_results:
                status = "OK" if tr.error is None else f"ERR: {tr.error}"
                lines.append(
                    f"  {tr.tool_name} attempt={tr.attempt} {tr.latency_ms:.0f}ms {status}"
                )
        if state.execution_trace:
            lines.append("")
            lines.append("--- Execution Traces ---")
            for i, tr in enumerate(state.execution_trace):
                lines.append(f"  Run {i + 1}: {tr.get('total_latency_ms', 0):.0f}ms total")
        if state.decision:
            lines.append("")
            lines.append(f"--- Final Decision: {state.decision.final_decision} ---")
            lines.append(state.decision.reasoning)
        return "\n".join(lines)

    def attach_to_communication(self, state: ClaimWorkflowState) -> None:
        from schemas.agent_outputs import CommunicationOutput

        report = self.build_report(state)
        if state.communication:
            state.communication.audit_log = report
        else:
            state.communication = CommunicationOutput(audit_log=report)
