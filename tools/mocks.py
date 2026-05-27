"""In-process mock data when external APIs are unavailable."""

from __future__ import annotations

import hashlib
import re
from typing import Any

# Simulated historical claims for duplicate / semantic search
MOCK_CLAIMS_DB: list[dict[str, Any]] = [
    {
        "claim_id": "CLM-0882",
        "customer_id": "CUS-921",
        "incident_description": "Rear-end collision minor bumper damage",
        "payout_amount": 3200.0,
        "status": "closed",
        "phone": "555-0101",
    },
    {
        "claim_id": "CLM-0901",
        "customer_id": "CUS-442",
        "incident_description": "Side swipe parking lot",
        "payout_amount": 1800.0,
        "status": "closed",
        "phone": "555-0101",
    },
    {
        "claim_id": "CLM-0955",
        "customer_id": "CUS-921",
        "incident_description": "Windshield crack highway debris",
        "payout_amount": 650.0,
        "status": "closed",
        "phone": "555-0101",
    },
]

MOCK_POLICIES: dict[str, dict[str, Any]] = {
    "CUS-LOW": {
        "policy_active": True,
        "coverage_limit": 10000.0,
        "deductible": 500.0,
        "policy_number": "POL-AUTO-LOW",
        "policy_type": "Auto",
    },
    "CUS-921": {
        "policy_active": True,
        "coverage_limit": 10000.0,
        "deductible": 500.0,
        "policy_number": "POL-AUTO-921",
        "policy_type": "Auto",
    },
    "CUS-442": {
        "policy_active": True,
        "coverage_limit": 25000.0,
        "deductible": 1000.0,
        "policy_number": "POL-AUTO-442",
        "policy_type": "Auto",
    },
}

MOCK_OCR_TEXT: dict[str, str] = {
    "repair_invoice.pdf": (
        "INVOICE #INV-4421\n"
        "Claimant: John Smith\n"
        "Policy: POL-AUTO-921\n"
        "Date: 2025-05-10\n"
        "Repair total: $4,800.00\n"
        "Description: Rear bumper replacement and paint"
    ),
    "accident_photo_1.jpg": "Photo metadata only — no text layer detected.",
}

_sent_emails: list[dict[str, Any]] = []


def mock_policy_lookup(customer_id: str) -> dict[str, Any]:
    base = MOCK_POLICIES.get(
        customer_id,
        {
            "policy_active": False,
            "coverage_limit": 0.0,
            "deductible": 0.0,
            "policy_number": None,
            "policy_type": None,
        },
    )
    return {"customer_id": customer_id, **base, "source": "mock"}


def mock_fraud_check(
    customer_id: str,
    claim_id: str,
    incident_description: str = "",
) -> dict[str, Any]:
    if customer_id == "CUS-LOW":
        return {
            "risk_score": 0.1,
            "signals": [],
            "recommendation": "clear",
            "source": "cached_model",
            "used_cached_model": True,
            "claim_id": claim_id,
            "customer_id": customer_id,
        }
    signals: list[str] = []
    risk = 0.15
    customer_claims = [c for c in MOCK_CLAIMS_DB if c["customer_id"] == customer_id]
    if len(customer_claims) >= 2:
        signals.append("high_claim_frequency")
        risk += 0.25
    phones = {c.get("phone") for c in MOCK_CLAIMS_DB}
    if len(phones) < len(MOCK_CLAIMS_DB):
        signals.append("duplicate_phone")
        risk += 0.2
    if "total" in incident_description.lower() and "4800" in incident_description:
        risk += 0.05
    risk = min(round(risk, 2), 1.0)
    recommendation = (
        "block" if risk >= 0.7 else "investigate" if risk >= 0.4 else "clear"
    )
    return {
        "risk_score": risk,
        "signals": signals,
        "recommendation": recommendation,
        "source": "cached_model",
        "used_cached_model": True,
        "claim_id": claim_id,
        "customer_id": customer_id,
    }


def mock_ocr(document_path: str, provider: str = "primary") -> dict[str, Any]:
    filename = document_path.split("/")[-1].split("\\")[-1]
    text = MOCK_OCR_TEXT.get(
        filename,
        f"Mock OCR ({provider}): extracted placeholder text for {filename}",
    )
    confidence = 0.92 if filename.endswith(".pdf") else 0.55
    if provider == "fallback":
        confidence = min(confidence + 0.15, 0.98)
        if filename.endswith(".jpg"):
            text = MOCK_OCR_TEXT.get("repair_invoice.pdf", text)[:120]
    fields: dict[str, str] = {}
    for pattern, key in [
        (r"Policy:\s*(\S+)", "policy_number"),
        (r"Date:\s*([\d-]+)", "invoice_date"),
        (r"total:\s*\$?([\d,.]+)", "amount"),
    ]:
        m = re.search(pattern, text, re.IGNORECASE)
        if m:
            fields[key] = m.group(1)
    return {
        "document_path": document_path,
        "extracted_text": text,
        "confidence": round(confidence, 2),
        "provider": provider,
        "fields": fields,
        "source": "mock",
    }


def _tokenize(text: str) -> set[str]:
    return {w.lower() for w in re.findall(r"[a-zA-Z0-9]+", text) if len(w) > 2}


def mock_claim_search(
    query: str,
    customer_id: str | None = None,
    *,
    duplicate_check: bool = False,
) -> dict[str, Any]:
    q_tokens = _tokenize(query)
    matches: list[dict[str, Any]] = []
    for row in MOCK_CLAIMS_DB:
        if customer_id and row["customer_id"] != customer_id:
            continue
        desc_tokens = _tokenize(row["incident_description"])
        if not q_tokens:
            score = 0.0
        else:
            score = len(q_tokens & desc_tokens) / len(q_tokens)
        if score >= 0.2 or duplicate_check:
            matches.append(
                {
                    "claim_id": row["claim_id"],
                    "customer_id": row["customer_id"],
                    "similarity_score": round(min(score + 0.1, 1.0), 2),
                    "incident_description": row["incident_description"],
                    "payout_amount": row["payout_amount"],
                    "status": row["status"],
                }
            )
    matches.sort(key=lambda m: m["similarity_score"], reverse=True)
    duplicate = duplicate_check and any(m["similarity_score"] >= 0.5 for m in matches)
    total_payout = sum(m.get("payout_amount") or 0 for m in matches)
    return {
        "query": query,
        "matches": matches[:10],
        "duplicate_detected": duplicate,
        "total_historical_payout": total_payout,
        "source": "mock",
    }


def mock_send_email(
    recipient: str,
    subject: str,
    body: str,
    *,
    escalation_alert: bool = False,
) -> dict[str, Any]:
    msg_id = hashlib.sha256(f"{recipient}:{subject}".encode()).hexdigest()[:16]
    record = {
        "message_id": f"msg-{msg_id}",
        "recipient": recipient,
        "subject": subject,
        "channel": "email",
        "sent": True,
        "escalation_alert": escalation_alert,
        "source": "mock",
    }
    _sent_emails.append({**record, "body_preview": body[:80]})
    return record


def get_sent_emails() -> list[dict[str, Any]]:
    return list(_sent_emails)
