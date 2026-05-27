# Claim Orchestrator (Anthropic) — Production Architecture

Enterprise multi-agent insurance claims processing built **only** on the [Anthropic Python SDK](https://github.com/anthropics/anthropic-sdk-python) with **Claude tool use**. No LangChain, LangGraph, or other agent frameworks.

---

## 1. System Overview

```mermaid
flowchart TB
    subgraph API["API Layer"]
        FAST[FastAPI]
    end

    subgraph WF["Workflow Layer"]
        ORCH[ClaimWorkflowOrchestrator]
        RETRY[RetryController]
    end

    subgraph AGENTS["Agent Layer"]
        BA[BaseAgent + Claude loop]
        A1[Intake]
        A2[Document Verification]
        A3[Fraud Detection]
        A4[Payout Estimation]
        A5[Decision]
        A6[Communication]
    end

    subgraph TOOLS["Tool Layer"]
        REG[ToolRegistry]
        T1[Policy Lookup]
        T2[Fraud API]
        T3[OCR]
        T4[Claim Search]
        T5[Email]
        T6[Human Approval]
    end

    subgraph MEM["Memory Layer"]
        SM[StateManager]
        SQL[(SQLite)]
        REDIS[(Redis cache)]
    end

    subgraph OBS["Observability"]
        LOG[structlog JSON]
        TRACE[WorkflowTracer]
    end

    FAST --> ORCH
    ORCH --> BA
    BA --> REG
    REG --> T1 & T2 & T3 & T4 & T5 & T6
    ORCH --> SM
    SM --> SQL
    SM -.-> REDIS
    ORCH --> RETRY
    BA & ORCH & REG --> LOG
    ORCH --> TRACE
```

---

## 2. Modular Package Layout

| Module | Responsibility |
|--------|----------------|
| `config/` | Environment-driven settings (models, thresholds, Redis/SQLite) |
| `schemas/` | Typed Pydantic models: claims, agent outputs, workflow state |
| `agents/` | `BaseAgent`: Anthropic multi-turn + tool_use loop; specialist agents plug in |
| `tools/` | `ToolRegistry`: Claude `ToolParam` definitions + async handlers |
| `workflows/` | `ClaimWorkflowOrchestrator` async phase router; `RetryController` |
| `memory/` | `StateManager`: SQLite source of truth, optional Redis hot cache |
| `observability/` | structlog + `WorkflowTracer` spans (latency, tokens, tool calls) |
| `prompts/` | Agent system prompts (added per agent in later prompts) |
| `api/` | FastAPI HTTP surface (later prompt) |
| `tests/` | Unit/integration tests |

---

## 3. Async Workflow Model

All I/O-bound work is **async**:

- Anthropic `AsyncAnthropic.messages.create`
- Tool handlers (`async def`)
- SQLite via `aiosqlite`
- Redis via `redis.asyncio`
- HTTP tools via `httpx.AsyncClient`

The orchestrator runs a **phase loop**:

```
INTAKE → DOCUMENT_VERIFICATION → FRAUD → PAYOUT → DECISION → COMMUNICATION → DONE
                              ↘ HUMAN_REVIEW (pause) ↗
```

- State is **saved after every phase**
- Human-in-the-loop sets `status=awaiting_human` and breaks the loop
- `resume_claim(claim_id)` reloads state and continues

---

## 4. Tool Orchestration

Claude emits `tool_use` blocks → `ToolRegistry.execute_tool_use_block`:

1. Parse tool input JSON
2. Run handler with `ToolContext` (claim_id, workflow state)
3. Apply per-tool timeout via `RetryController`
4. Append `ToolResultRecord` to state
5. Return `tool_result` message to Claude

Tool definitions map 1:1 to Anthropic `ToolParam` schemas. Agents declare which tools they need via `AgentConfig.tool_names`.

---

## 5. Memory / State Management

`ClaimWorkflowState` is the single source of structured truth:

| Field | Purpose |
|-------|---------|
| `phase`, `status` | Workflow position |
| Agent outputs | `intake`, `document_verification`, … |
| `retries` | Per-loop counters |
| `tool_results` | Full tool audit |
| `audit_trail` | Agent/orchestrator events |
| `escalation_reasons`, `human_review` | HITL |
| `degraded_mode`, `model_used` | Fallback tracking |

**Persistence strategy:**

- **Write:** SQLite always; Redis best-effort cache if `USE_REDIS=true`
- **Read:** Redis → SQLite fallback

---

## 6. Retry & Resilience

| Layer | Mechanism |
|-------|-----------|
| `RetryController` | Exponential backoff, max attempts, optional timeout, fallback callable |
| Tool execution | Per-tool timeout (default 5s) |
| LLM | Primary model → fallback model on `APIError` (`degraded_mode`) |
| Fraud API | 3 retries → cached model (implemented in tools prompt) |
| OCR | Up to 3 attempts, alternate provider (implemented in agents prompt) |

`RetryExhaustedError` propagates to orchestrator → `status=failed` + audit entry.

---

## 7. Observability

**Structured logging** (`structlog`, JSON):

- `claim_id`, `phase` via context vars
- `tool_executed`, `agent_span`, `phase_enter`, `workflow_finished`
- Optional prompt logging (`LOG_PROMPTS=true`)

**Tracing** (`WorkflowTracer`):

- Per-phase `AgentSpan`: latency_ms, input/output tokens, tool_calls
- End-of-run `trace_summary` persisted in audit trail

Future: export spans to OpenTelemetry / dashboard (bonus).

---

## 8. Agent ↔ Claude Integration

`BaseAgent.run()`:

```
User message + context
    → messages.create(tools=[...])
    → stop_reason == tool_use?
         YES → registry.execute → tool_result → loop
         NO  → parse JSON structured output → AgentRunResult
```

Structured outputs: agents return JSON in final assistant text; `_parse_structured_output` extracts it.

---

## 9. Configuration

See `.env.example`. Key knobs:

- `ANTHROPIC_MODEL` / `ANTHROPIC_FALLBACK_MODEL`
- Decision thresholds (`FRAUD_ESCALATE_MIN`, `PAYOUT_ESCALATE_MIN`, …)
- Retry limits (`MAX_OCR_RETRIES`, `FRAUD_API_MAX_RETRIES`, …)
- `USE_REDIS`, `SQLITE_PATH`

---

## 10. Extension Points (Next Prompts)

| Prompt | Module to extend |
|--------|------------------|
| Mandatory tools | `tools/*.py`, `build_default_registry()` |
| Specialist agents | `agents/intake.py`, … + `prompts/` |
| Loops & HITL | `workflows/orchestrator.py`, `workflows/loops.py` |
| API & UI | `api/`, `ui/` |
| Mocks | `mocks/` |

---

## 11. Design Principles

1. **Anthropic-only** — no alternate agent frameworks
2. **Stateless agents, stateful workflow** — all context in `ClaimWorkflowState`
3. **Fail visible** — retries logged; degraded mode flagged
4. **Testable seams** — inject `ToolRegistry`, `StateManager`, `AsyncAnthropic` client
5. **Minimal phase coupling** — orchestrator routes; agents do not call each other directly
