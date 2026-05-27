"""Local mock HTTP API for tool integration testing (port 8001)."""

from typing import Any

from fastapi import FastAPI
from pydantic import BaseModel

from tools import mocks

app = FastAPI(title="Claim Orchestrator Mock APIs")


@app.get("/policy/{customer_id}")
async def policy_lookup(customer_id: str) -> dict[str, Any]:
    return mocks.mock_policy_lookup(customer_id)


class FraudRequest(BaseModel):
    customer_id: str
    claim_id: str
    incident_description: str = ""
    estimated_damage: float = 0


@app.post("/fraud/check")
async def fraud_check(body: FraudRequest) -> dict[str, Any]:
    return mocks.mock_fraud_check(
        body.customer_id, body.claim_id, body.incident_description
    )


class OcrRequest(BaseModel):
    document_path: str
    provider: str = "primary"


@app.post("/ocr/extract")
async def ocr_extract(body: OcrRequest) -> dict[str, Any]:
    return mocks.mock_ocr(body.document_path, body.provider)


class ClaimSearchRequest(BaseModel):
    query: str
    customer_id: str | None = None
    duplicate_check: bool = False


@app.post("/claims/search")
async def claims_search(body: ClaimSearchRequest) -> dict[str, Any]:
    return mocks.mock_claim_search(
        body.query, body.customer_id, duplicate_check=body.duplicate_check
    )


class EmailRequest(BaseModel):
    recipient: str
    subject: str
    body: str
    claim_id: str = ""
    escalation_alert: bool = False


@app.post("/notifications/email")
async def send_email(body: EmailRequest) -> dict[str, Any]:
    return mocks.mock_send_email(
        body.recipient,
        body.subject,
        body.body,
        escalation_alert=body.escalation_alert,
    )
