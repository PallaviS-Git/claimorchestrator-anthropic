"""Unified memory layer: SQLite source of truth + optional Redis cache."""

from config.settings import get_settings
from memory.redis_store import RedisStateCache
from memory.sqlite_store import SQLiteStateStore
from observability.logger import get_logger
from schemas.workflow_state import ClaimWorkflowState, ToolResultRecord

logger = get_logger(__name__)


class StateManager:
    """
    Persists claim workflow state, tool results, and audit entries.
    Read path: Redis (if enabled) -> SQLite fallback.
    Write path: SQLite always, Redis best-effort.
    """

    def __init__(self) -> None:
        settings = get_settings()
        self._sqlite = SQLiteStateStore(settings.sqlite_path)
        self._redis: RedisStateCache | None = None
        if settings.use_redis:
            self._redis = RedisStateCache(settings.redis_url)

    async def initialize(self) -> None:
        await self._sqlite.initialize()
        if self._redis:
            await self._redis.connect()
        logger.info("state_manager_initialized", redis=bool(self._redis))

    async def shutdown(self) -> None:
        if self._redis:
            await self._redis.close()

    async def create(self, state: ClaimWorkflowState) -> ClaimWorkflowState:
        await self.save(state)
        return state

    async def save(self, state: ClaimWorkflowState) -> None:
        state.touch()
        await self._sqlite.save(state)
        if self._redis:
            try:
                await self._redis.set(state)
            except Exception as exc:
                logger.warning("redis_cache_write_failed", error=str(exc))

    async def load(self, claim_id: str) -> ClaimWorkflowState | None:
        if self._redis:
            try:
                cached = await self._redis.get(claim_id)
                if cached:
                    return cached
            except Exception as exc:
                logger.warning("redis_cache_read_failed", error=str(exc))
        return await self._sqlite.load(claim_id)

    async def record_tool_result(
        self,
        state: ClaimWorkflowState,
        record: ToolResultRecord,
    ) -> None:
        state.tool_results.append(record)
        await self.save(state)

    async def list_awaiting_human(self, limit: int = 50) -> list[ClaimWorkflowState]:
        from schemas.workflow_state import ClaimStatus

        return await self._sqlite.list_by_status(ClaimStatus.AWAITING_HUMAN.value, limit)

    async def list_claims(
        self,
        limit: int = 100,
        offset: int = 0,
        status: str | None = None,
    ) -> list[ClaimWorkflowState]:
        return await self._sqlite.list_all(limit=limit, offset=offset, status=status)

    async def count_claims(self, status: str | None = None) -> int:
        return await self._sqlite.count_all(status=status)

    @property
    def sqlite_store(self) -> SQLiteStateStore:
        return self._sqlite
