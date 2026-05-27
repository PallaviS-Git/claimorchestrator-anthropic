# claimorchestrator-anthropic

Production **multi-agent insurance claims workflow** using the Anthropic Python SDK and Claude tool use only.

## Complete workflow

```
Submit claim
    → Intake Agent (missing-info loop)
    → Document Verification Agent (OCR retry loop)
    → Fraud Detection Agent (reassessment loop)
    → Payout Estimation Agent
    → Decision Agent
    → Communication Agent
    → DONE

Escalation at any threshold → HUMAN_REVIEW → resume after adjuster input
```

## Features

| Capability | Implementation |
|------------|----------------|
| **6 specialist agents** | `agents/specialists.py` + `agents/prompts.py` |
| **6 Claude tools** | policy, fraud, OCR, claim search, email, human approval |
| **Tool orchestration** | `ToolRegistry` + agent tool-use loop |
| **Loops** | `workflows/loops.py` (intake, OCR, fraud) |
| **Retries** | `RetryController` on tools and agents |
| **Fallbacks** | `AgentFallback` + API mock fallbacks |
| **Human escalation** | `human_approval` tool + `submit_human_review()` |
| **Audit logs** | `observability/audit.py` + SQLite `audit_events` |
| **Execution tracing** | `WorkflowTracer` spans persisted on state |

## Quick start

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env

# Run sample claim (offline mocks)
set USE_MOCK_APIS=true
set USE_MOCK_AGENTS=true
python scripts/run_claim.py samples/sample_claim.json

# API server
uvicorn api.main:app --reload --port 8000

# Mock external APIs (optional)
uvicorn mocks.api_server:app --port 8001

# Tests
pytest tests/ -v
```

## API endpoints

| Method | Path | Description |
|--------|------|-------------|
| POST | `/claims` | Start new claim workflow |
| GET | `/claims/{id}` | Get status |
| POST | `/claims/{id}/human-review` | Submit adjuster decision |
| GET | `/claims/{id}/audit` | Full audit log |
| GET | `/claims/{id}/trace` | Execution trace JSON |
| GET | `/escalations` | List claims awaiting human |

## Environment

| Variable | Description |
|----------|-------------|
| `ANTHROPIC_API_KEY` | Required for live Claude agents |
| `USE_MOCK_AGENTS` | Rule-based agent fallbacks |
| `USE_MOCK_APIS` | In-process tool mocks |
| `SQLITE_PATH` | State DB path (default `data/claims.db`) |

## Project structure

```
agents/          # BaseAgent, manager, fallbacks, prompts
tools/           # Claude tool handlers
workflows/       # Orchestrator, loops, escalation, retries
memory/          # SQLite + Redis state
observability/   # Logging, tracing, audit
api/             # FastAPI
samples/         # Example claim JSON
tests/           # Unit + E2E tests
docs/            # Architecture
```

## License

See [LICENSE](LICENSE).
