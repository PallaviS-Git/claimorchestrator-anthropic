"""Claim input and normalized claim schemas."""

from typing import Any

from pydantic import BaseModel, Field, field_validator


class ClaimInput(BaseModel):
    """Raw claim submission from customer or API."""

    claim_id: str
    customer_id: str
    policy_type: str
    incident_description: str
    estimated_damage: float = Field(ge=0)
    documents: list[str] = Field(default_factory=list)
    policy_number: str | None = None
    incident_date: str | None = None
    claimant_name: str | None = None
    additional_data: dict[str, Any] = Field(default_factory=dict)

    @field_validator("claim_id", "customer_id", "policy_type", "incident_description")
    @classmethod
    def non_empty_strings(cls, v: str) -> str:
        if not v or not v.strip():
            raise ValueError("Field cannot be empty")
        return v.strip()


class ClaimSubmission(BaseModel):
    """API wrapper for new claim processing."""

    claim: ClaimInput
    customer_history: dict[str, Any] = Field(default_factory=dict)
    policy_details: dict[str, Any] = Field(default_factory=dict)


class NormalizedClaim(BaseModel):
    """Structured claim after intake normalization."""

    claim_id: str
    customer_id: str
    policy_type: str
    policy_number: str | None = None
    incident_description: str
    incident_date: str | None = None
    claimant_name: str | None = None
    estimated_damage: float
    documents: list[str]
    missing_fields: list[str] = Field(default_factory=list)
    is_complete: bool = False
    confidence_score: float = Field(ge=0, le=1, default=0.0)
