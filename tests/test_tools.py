"""Tests for Claude-callable tools (mock fallback, no live API)."""

import pytest

from memory.state_manager import StateManager
from schemas.workflow_state import ClaimWorkflowState, WorkflowPhase
from tools.base import ToolContext
from tools.registry import build_default_registry


@pytest.fixture
def registry():
    return build_default_registry()


@pytest.fixture
def ctx():
    state = ClaimWorkflowState(claim_id="CLM-1001", phase=WorkflowPhase.INTAKE)
    return ToolContext(claim_id="CLM-1001", state=state)


@pytest.mark.asyncio
async def test_registry_has_five_tools(registry):
    names = set(registry.list_names())
    assert names == {
        "policy_lookup",
        "fraud_check",
        "ocr_extract",
        "claim_database_search",
        "email_notification",
        "human_approval",
    }


@pytest.mark.asyncio
async def test_policy_lookup_mock(registry, ctx):
    result = await registry.execute(
        "policy_lookup", {"customer_id": "CUS-921"}, ctx
    )
    assert result.success
    assert result.data["policy_active"] is True
    assert result.data["coverage_limit"] == 10000.0
    assert ctx.state.policy_details["deductible"] == 500.0


@pytest.mark.asyncio
async def test_fraud_check_mock(registry, ctx):
    result = await registry.execute(
        "fraud_check",
        {
            "customer_id": "CUS-921",
            "claim_id": "CLM-1001",
            "incident_description": "Rear-end collision",
        },
        ctx,
    )
    assert result.success
    assert 0 <= result.data["risk_score"] <= 1
    assert isinstance(result.data["signals"], list)


@pytest.mark.asyncio
async def test_ocr_extract_pdf(registry, ctx):
    result = await registry.execute(
        "ocr_extract",
        {"document_path": "repair_invoice.pdf", "provider": "primary"},
        ctx,
    )
    assert result.success
    assert result.data["confidence"] >= 0.75
    assert "INVOICE" in result.data["extracted_text"]
    assert "policy_number" in result.data["fields"]


@pytest.mark.asyncio
async def test_claim_search_duplicate(registry, ctx):
    result = await registry.execute(
        "claim_database_search",
        {
            "query": "rear-end collision bumper",
            "customer_id": "CUS-921",
            "duplicate_check": True,
        },
        ctx,
    )
    assert result.success
    assert len(result.data["matches"]) >= 1
    assert result.data["total_historical_payout"] > 0


@pytest.mark.asyncio
async def test_email_notification(registry, ctx):
    result = await registry.execute(
        "email_notification",
        {
            "recipient": "customer@example.com",
            "subject": "Claim update",
            "body": "Your claim CLM-1001 was received.",
        },
        ctx,
    )
    assert result.success
    assert result.data["sent"] is True
    assert result.data["message_id"].startswith("msg-")


@pytest.mark.asyncio
async def test_tool_definitions_are_valid_json_schema(registry):
    defs = registry.get_definitions()
    assert len(defs) == 6
    for d in defs:
        name = d["name"] if isinstance(d, dict) else d.name
        schema = d["input_schema"] if isinstance(d, dict) else d.input_schema
        assert name
        assert schema["type"] == "object"


def test_prompts_loader():
    from prompts.loader import load_tools_json, load_tools_xml, tool_prompt_block

    assert "policy_lookup" in load_tools_json()
    assert "<tool name=\"ocr_extract\">" in load_tools_xml()
    assert "tool_instructions" in tool_prompt_block("json")
