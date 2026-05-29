"""Tests for list claims API and persistence."""

import pytest

from memory.sqlite_store import SQLiteStateStore
from schemas.claim import ClaimInput, ClaimSubmission
from schemas.workflow_state import ClaimStatus, ClaimWorkflowState, WorkflowPhase
from workflows.orchestrator import ClaimWorkflowOrchestrator


@pytest.mark.asyncio
async def test_sqlite_list_all_and_count(tmp_path):
    db = tmp_path / "list.db"
    store = SQLiteStateStore(str(db))
    await store.initialize()

    for i, status in enumerate(
        [ClaimStatus.COMPLETED, ClaimStatus.AWAITING_HUMAN, ClaimStatus.IN_PROGRESS]
    ):
        await store.save(
            ClaimWorkflowState(
                claim_id=f"CLM-LIST-{i}",
                status=status,
                phase=WorkflowPhase.DONE,
            )
        )

    all_claims = await store.list_all(limit=10)
    assert len(all_claims) == 3
    assert await store.count_all() == 3

    human = await store.list_all(status=ClaimStatus.AWAITING_HUMAN.value)
    assert len(human) == 1
    assert human[0].claim_id == "CLM-LIST-1"

    page = await store.list_all(limit=1, offset=1)
    assert len(page) == 1


@pytest.mark.asyncio
async def test_orchestrator_list_claims(tmp_path, monkeypatch):
    monkeypatch.setenv("SQLITE_PATH", str(tmp_path / "claims.db"))
    from config.settings import get_settings

    get_settings.cache_clear()

    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()

    await orch.start_claim(
        ClaimSubmission(
            claim=ClaimInput(
                claim_id="CLM-API-LIST-1",
                customer_id="CUS-LOW",
                policy_type="Auto",
                incident_description="Minor scratch",
                estimated_damage=1200,
                documents=["repair_invoice.pdf"],
                policy_number="POL-AUTO-LOW",
                incident_date="2025-05-10",
                claimant_name="Jane Doe",
            )
        )
    )

    claims = await orch.list_claims()
    assert len(claims) >= 1
    assert any(c.claim_id == "CLM-API-LIST-1" for c in claims)
    assert await orch.count_claims() >= 1

    await orch.shutdown()
