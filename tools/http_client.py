"""Shared async HTTP client with retries and structured error handling."""

from typing import Any

import httpx

from config.settings import get_settings
from observability.logger import get_logger
from workflows.retries import RetryController, RetryExhaustedError, RetryPolicy

logger = get_logger(__name__)


class HttpClientError(Exception):
    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


async def request_json(
    method: str,
    url: str,
    *,
    json_body: dict[str, Any] | None = None,
    params: dict[str, Any] | None = None,
    max_attempts: int | None = None,
    timeout_seconds: float | None = None,
    operation: str = "http_request",
) -> dict[str, Any]:
    settings = get_settings()
    attempts = max_attempts or settings.fraud_api_max_retries
    timeout = timeout_seconds or settings.tool_timeout_seconds

    async def _call() -> dict[str, Any]:
        async with httpx.AsyncClient(timeout=timeout) as client:
            response = await client.request(method, url, json=json_body, params=params)
            if response.status_code >= 400:
                raise HttpClientError(
                    f"HTTP {response.status_code}: {response.text[:200]}",
                    status_code=response.status_code,
                )
            return response.json()

    controller = RetryController(
        RetryPolicy(max_attempts=attempts, timeout_seconds=timeout)
    )
    try:
        data = await controller.execute(_call, operation=operation)
        logger.info("http_success", operation=operation, url=url, method=method)
        return data
    except RetryExhaustedError as exc:
        logger.error("http_exhausted", operation=operation, url=url, error=str(exc))
        raise HttpClientError(str(exc)) from exc
