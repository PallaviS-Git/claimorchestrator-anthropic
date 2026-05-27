"""Factory for specialist Claude agents."""

from agents.base import AgentConfig, BaseAgent
from agents.prompts import (
    COMMUNICATION_SYSTEM,
    DECISION_SYSTEM,
    DOCUMENT_VERIFICATION_SYSTEM,
    FRAUD_DETECTION_SYSTEM,
    INTAKE_SYSTEM,
    PAYOUT_ESTIMATION_SYSTEM,
)
from tools.registry import ToolRegistry


def build_specialist_agents(tools: ToolRegistry) -> dict[str, BaseAgent]:
    configs = [
        AgentConfig(name="intake", system_prompt=INTAKE_SYSTEM, tool_names=[]),
        AgentConfig(
            name="document_verification",
            system_prompt=DOCUMENT_VERIFICATION_SYSTEM,
            tool_names=["ocr_extract"],
        ),
        AgentConfig(
            name="fraud_detection",
            system_prompt=FRAUD_DETECTION_SYSTEM,
            tool_names=["fraud_check", "claim_database_search"],
        ),
        AgentConfig(
            name="payout_estimation",
            system_prompt=PAYOUT_ESTIMATION_SYSTEM,
            tool_names=["policy_lookup"],
        ),
        AgentConfig(name="decision", system_prompt=DECISION_SYSTEM, tool_names=[]),
        AgentConfig(
            name="communication",
            system_prompt=COMMUNICATION_SYSTEM,
            tool_names=["email_notification"],
        ),
    ]
    return {c.name: BaseAgent(c, tools) for c in configs}
