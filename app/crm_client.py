"""Клиент CRM для бэкенда. Только чтение. Таймаут, один повтор при сетевой ошибке, circuit breaker."""

import time
from dataclasses import dataclass

import httpx

from .config import CRM_TIMEOUT_S, CRM_URL
from .resilience import CircuitBreaker


@dataclass(frozen=True)
class CrmContext:
    client_id: str
    client_name: str
    client_segment: str
    tenure_months: int
    active_products: tuple[str, ...]


class CrmUnavailable(Exception):
    """CRM недоступна или в circuit breaker. Вызывающий код работает без обогащения и помечает это в трейсе."""


class CrmClient:
    def __init__(self, base_url: str = CRM_URL, timeout_s: float = CRM_TIMEOUT_S, transport=None) -> None:
        self._http = httpx.Client(base_url=base_url, timeout=timeout_s, transport=transport)
        self._breaker = CircuitBreaker()

    def get_context(self, client_id: str) -> CrmContext | None:
        """Возвращает профиль или None, если клиента нет. Бросает CrmUnavailable при сбое."""
        if not self._breaker.allow():
            raise CrmUnavailable("circuit open")

        last_error = "unknown"
        for attempt in range(2):  # всего две попытки, повтор только при сетевой ошибке
            try:
                resp = self._http.get(f"/crm/v1/clients/{client_id}")
            except httpx.TransportError as exc:
                last_error = type(exc).__name__
                time.sleep(0.05 * (attempt + 1))
                continue

            if resp.status_code == 404:
                self._breaker.success()
                return None
            if resp.status_code == 200:
                try:
                    data = resp.json()
                    context = CrmContext(
                        client_id=data["client_id"],
                        client_name=data["client_name"],
                        client_segment=data["client_segment"],
                        tenure_months=int(data["tenure_months"]),
                        active_products=tuple(data["active_products"]),
                    )
                except (KeyError, TypeError, ValueError):
                    last_error = "bad response"  # CRM нарушила контракт: работаем без неё, а не падаем
                    break
                self._breaker.success()
                return context
            last_error = f"http {resp.status_code}"
            break  # 5xx не повторяем, чтобы не удваивать задержку

        self._breaker.failure()
        raise CrmUnavailable(last_error)

    def close(self) -> None:
        self._http.close()
