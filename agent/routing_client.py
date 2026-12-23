"""Client for the backend's internal routing service."""

import httpx
from pydantic import ValidationError

from routing.contract import RoutingResult


class RoutingUnavailable(Exception):
    """The routing service did not return a valid result."""


class RoutingClient:
    def __init__(self, base_url: str, transport: httpx.BaseTransport | None = None) -> None:
        self._http = httpx.Client(
            base_url=base_url, timeout=httpx.Timeout(2.0, connect=0.5), transport=transport, trust_env=False,
        )

    def route(self, message: dict) -> dict:
        try:
            response = self._http.post("/v1/route", json=message)
            response.raise_for_status()
            return RoutingResult.model_validate_json(response.content).model_dump()
        except (httpx.HTTPError, ValidationError) as exc:
            raise RoutingUnavailable from exc

    def close(self) -> None:
        self._http.close()
