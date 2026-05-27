from workflows.escalation import apply_escalation, evaluate_escalation
from workflows.retries import RetryController, RetryPolicy

__all__ = [
    "RetryController",
    "RetryPolicy",
    "evaluate_escalation",
    "apply_escalation",
]


def __getattr__(name: str):
    if name == "ClaimWorkflowOrchestrator":
        from workflows.orchestrator import ClaimWorkflowOrchestrator

        return ClaimWorkflowOrchestrator
    raise AttributeError(name)
