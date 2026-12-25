"""Клиент агента: чёрный ящик по HTTP. Таймаут, один повтор при сетевой ошибке, circuit breaker, проверка контракта."""

import time

import httpx
from pydantic import ValidationError

from ..config import AGENT_TIMEOUT_S, AGENT_URL
from ..resilience import CircuitBreaker
from .contract import AgentResponse


class AgentUnavailable(Exception):
    """Сеть, таймаут, 5xx или открыт breaker."""


class AgentInvalid(Exception):
    """Агент ответил, но ответ не соответствует контракту."""


class AgentClient:
    def __init__(self, base_url: str = AGENT_URL, timeout_s: float = AGENT_TIMEOUT_S, transport=None) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)
        self._breaker = CircuitBreaker(threshold=3, cooldown_s=30.0)

    def process(self, payload: dict) -> AgentResponse:
        if not self._breaker.allow():
            raise AgentUnavailable("circuit open")

        last_error = "unknown"
        deadline = time.monotonic() + self._http.timeout.read
        for attempt in range(2):
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                break
            try:
                resp = self._http.post(
                    "/v1/process",
                    timeout=remaining,
                    json=payload,
                    headers={"Idempotency-Key": payload["idempotency_key"]},
                )
            except httpx.TransportError as exc:
                last_error = type(exc).__name__
                if isinstance(exc, httpx.ReadTimeout):
                    break
                time.sleep(0.1 * (attempt + 1))
                continue

            if resp.status_code >= 500:
                self._breaker.failure()
                raise AgentUnavailable(f"http {resp.status_code}")
            if resp.status_code != 200:
                self._breaker.failure()
                raise AgentInvalid(f"http {resp.status_code}")

            try:
                parsed = AgentResponse.model_validate(resp.json())
            except (ValidationError, ValueError) as exc:
                # Ошибка контракта — не сбой связи, breaker не трогаем
                raise AgentInvalid(str(exc)[:500]) from exc

            self._breaker.success()
            return parsed

        self._breaker.failure()
        raise AgentUnavailable(last_error)

    def close(self) -> None:
        self._http.close()
