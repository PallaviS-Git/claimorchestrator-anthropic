"""Optional Redis cache layer for hot claim state."""

import json

from redis.asyncio import Redis

from schemas.workflow_state import ClaimWorkflowState


class RedisStateCache:
    KEY_PREFIX = "claim:state:"

    def __init__(self, redis_url: str, ttl_seconds: int = 86400) -> None:
        self._redis_url = redis_url
        self._ttl = ttl_seconds
        self._client: Redis | None = None

    async def connect(self) -> None:
        self._client = Redis.from_url(self._redis_url, decode_responses=True)

    async def close(self) -> None:
        if self._client:
            await self._client.aclose()

    def _key(self, claim_id: str) -> str:
        return f"{self.KEY_PREFIX}{claim_id}"

    async def set(self, state: ClaimWorkflowState) -> None:
        if not self._client:
            return
        await self._client.setex(
            self._key(state.claim_id),
            self._ttl,
            state.model_dump_json(),
        )

    async def get(self, claim_id: str) -> ClaimWorkflowState | None:
        if not self._client:
            return None
        raw = await self._client.get(self._key(claim_id))
        if not raw:
            return None
        return ClaimWorkflowState.model_validate_json(raw)

    async def delete(self, claim_id: str) -> None:
        if self._client:
            await self._client.delete(self._key(claim_id))
