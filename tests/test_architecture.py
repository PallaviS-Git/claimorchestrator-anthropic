"""Smoke tests for architecture layers (no live Anthropic API)."""

import pytest

from memory.sqlite_store import SQLiteStateStore
from schemas.claim import ClaimInput, ClaimSubmission
from schemas.workflow_state import ClaimStatus, ClaimWorkflowState, WorkflowPhase
from tools.registry import ToolRegistry
from workflows.retries import RetryController, RetryExhaustedError, RetryPolicy


@pytest.mark.asyncio
async def test_sqlite_state_roundtrip(tmp_path):
    db = tmp_path / "test.db"
    store = SQLiteStateStore(str(db))
    await store.initialize()

    state = ClaimWorkflowState(
        claim_id="CLM-TEST",
        status=ClaimStatus.IN_PROGRESS,
        phase=WorkflowPhase.INTAKE,
    )
    await store.save(state)
    loaded = await store.load("CLM-TEST")
    assert loaded is not None
    assert loaded.claim_id == "CLM-TEST"


@pytest.mark.asyncio
async def test_retry_controller_success():
    calls = {"n": 0}

    async def flaky():
        calls["n"] += 1
        if calls["n"] < 2:
            raise ConnectionError("transient")
        return "ok"

    result = await RetryController(RetryPolicy(max_attempts=3)).execute(
        flaky, operation="test"
    )
    assert result == "ok"
    assert calls["n"] == 2


@pytest.mark.asyncio
async def test_retry_exhausted():
    async def always_fail():
        raise RuntimeError("fail")

    with pytest.raises(RetryExhaustedError):
        await RetryController(RetryPolicy(max_attempts=2)).execute(
            always_fail, operation="test"
        )


def test_tool_registry_empty():
    reg = ToolRegistry()
    assert reg.list_names() == []


@pytest.mark.asyncio
async def test_orchestrator_stub_pipeline(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "claims.db"))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "test-key")

    from config.settings import get_settings

    get_settings.cache_clear()

    from workflows.orchestrator import ClaimWorkflowOrchestrator

    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()

    submission = ClaimSubmission(
        claim=ClaimInput(
            claim_id="CLM-1001",
            customer_id="CUS-LOW",
            policy_type="Auto",
            incident_description="Minor parking scratch",
            estimated_damage=1200,
            documents=["repair_invoice.pdf"],
            policy_number="POL-AUTO-LOW",
            incident_date="2025-05-10",
            claimant_name="Jane Doe",
        )
    )
    result = await orch.start_claim(submission)
    assert result.phase == WorkflowPhase.DONE
    assert result.status == ClaimStatus.COMPLETED
    await orch.shutdown()
