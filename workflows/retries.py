"""Async retry controller with backoff, timeouts, and fallback hooks."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import TypeVar

from observability.logger import get_logger

logger = get_logger(__name__)

T = TypeVar("T")


@dataclass
class RetryPolicy:
    max_attempts: int = 3
    base_delay_seconds: float = 0.5
    max_delay_seconds: float = 8.0
    exponential_base: float = 2.0
    timeout_seconds: float | None = None


class RetryExhaustedError(Exception):
    def __init__(self, message: str, last_error: Exception | None = None) -> None:
        super().__init__(message)
        self.last_error = last_error


class RetryController:
    """Executes async callables with retries, optional timeout, and fallback."""

    def __init__(self, policy: RetryPolicy | None = None) -> None:
        self.policy = policy or RetryPolicy()

    def _delay(self, attempt: int) -> float:
        delay = self.policy.base_delay_seconds * (
            self.policy.exponential_base ** (attempt - 1)
        )
        return min(delay, self.policy.max_delay_seconds)

    async def execute(
        self,
        fn: Callable[[], Awaitable[T]],
        *,
        operation: str = "operation",
        fallback: Callable[[], Awaitable[T]] | None = None,
        on_retry: Callable[[int, Exception], Awaitable[None]] | None = None,
    ) -> T:
        last_error: Exception | None = None

        for attempt in range(1, self.policy.max_attempts + 1):
            try:
                if self.policy.timeout_seconds:
                    return await asyncio.wait_for(
                        fn(), timeout=self.policy.timeout_seconds
                    )
                return await fn()
            except asyncio.TimeoutError as exc:
                last_error = exc
                logger.warning(
                    "retry_timeout",
                    operation=operation,
                    attempt=attempt,
                    timeout_seconds=self.policy.timeout_seconds,
                )
            except Exception as exc:
                last_error = exc
                logger.warning(
                    "retry_failure",
                    operation=operation,
                    attempt=attempt,
                    error=str(exc),
                )

            if attempt < self.policy.max_attempts:
                if on_retry and last_error:
                    await on_retry(attempt, last_error)
                await asyncio.sleep(self._delay(attempt))

        if fallback:
            logger.info("retry_fallback", operation=operation)
            try:
                if self.policy.timeout_seconds:
                    return await asyncio.wait_for(
                        fallback(), timeout=self.policy.timeout_seconds
                    )
                return await fallback()
            except Exception as exc:
                raise RetryExhaustedError(
                    f"{operation} failed after {self.policy.max_attempts} attempts "
                    f"and fallback also failed",
                    last_error=exc,
                ) from exc

        raise RetryExhaustedError(
            f"{operation} failed after {self.policy.max_attempts} attempts",
            last_error=last_error,
        )
