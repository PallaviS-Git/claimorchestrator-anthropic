"""SQLite persistence for claim workflow state and audit trail."""

import json
from pathlib import Path

import aiosqlite

from schemas.workflow_state import ClaimWorkflowState


class SQLiteStateStore:
    def __init__(self, db_path: str) -> None:
        self.db_path = db_path

    async def initialize(self) -> None:
        Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS claim_states (
                    claim_id TEXT PRIMARY KEY,
                    state_json TEXT NOT NULL,
                    status TEXT NOT NULL,
                    phase TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                )
                """
            )
            await db.execute(
                """
                CREATE TABLE IF NOT EXISTS audit_events (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    claim_id TEXT NOT NULL,
                    event_json TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
                """
            )
            await db.commit()

    async def save(self, state: ClaimWorkflowState) -> None:
        payload = state.model_dump_json()
        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                """
                INSERT INTO claim_states (claim_id, state_json, status, phase, updated_at)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(claim_id) DO UPDATE SET
                    state_json=excluded.state_json,
                    status=excluded.status,
                    phase=excluded.phase,
                    updated_at=excluded.updated_at
                """,
                (
                    state.claim_id,
                    payload,
                    state.status.value,
                    state.phase.value,
                    state.updated_at.isoformat(),
                ),
            )
            await db.commit()

    async def load(self, claim_id: str) -> ClaimWorkflowState | None:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT state_json FROM claim_states WHERE claim_id = ?",
                (claim_id,),
            ) as cursor:
                row = await cursor.fetchone()
        if not row:
            return None
        return ClaimWorkflowState.model_validate_json(row[0])

    async def list_by_status(self, status: str, limit: int = 50) -> list[ClaimWorkflowState]:
        async with aiosqlite.connect(self.db_path) as db:
            async with db.execute(
                "SELECT state_json FROM claim_states WHERE status = ? LIMIT ?",
                (status, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        return [ClaimWorkflowState.model_validate_json(r[0]) for r in rows]

    async def append_audit(self, claim_id: str, event: dict) -> None:
        from datetime import datetime, timezone

        async with aiosqlite.connect(self.db_path) as db:
            await db.execute(
                "INSERT INTO audit_events (claim_id, event_json, created_at) VALUES (?, ?, ?)",
                (claim_id, json.dumps(event), datetime.now(timezone.utc).isoformat()),
            )
            await db.commit()
