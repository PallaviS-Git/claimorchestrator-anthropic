#!/usr/bin/env python3
"""CLI: run a claim through the complete workflow."""

import argparse
import asyncio
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from schemas.claim import ClaimSubmission
from workflows.orchestrator import ClaimWorkflowOrchestrator


async def main() -> None:
    parser = argparse.ArgumentParser(description="Run insurance claim workflow")
    parser.add_argument(
        "claim_file",
        nargs="?",
        default=str(ROOT / "samples" / "sample_claim.json"),
        help="Path to claim JSON file",
    )
    args = parser.parse_args()

    data = json.loads(Path(args.claim_file).read_text(encoding="utf-8"))
    submission = ClaimSubmission.model_validate(data)

    orch = ClaimWorkflowOrchestrator()
    await orch.initialize()
    try:
        state = await orch.start_claim(submission)
        print(f"\nClaim: {state.claim_id}")
        print(f"Status: {state.status.value} | Phase: {state.phase.value}")
        if state.decision:
            print(f"Decision: {state.decision.final_decision}")
            print(f"Reasoning: {state.decision.reasoning}")
        if state.payout_estimation:
            print(f"Payout: ${state.payout_estimation.estimated_payout:,.2f}")
        if state.fraud_detection:
            print(f"Fraud risk: {state.fraud_detection.fraud_risk_score}")
        if state.escalation_reasons:
            print(f"Escalations: {[r.value for r in state.escalation_reasons]}")
        print("\n--- Audit Log ---")
        print(await orch.get_audit_log(state.claim_id))
    finally:
        await orch.shutdown()


if __name__ == "__main__":
    asyncio.run(main())
