"""Internal HTTP contract between the agent and the routing service."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class RoutingRequest(BaseModel):
    request_id: str
    text: str = Field(min_length=1, max_length=4000)
    channel: Literal["app_chat", "web_chat", "email", "web_form", "messenger"]
    client_segment: str | None = None
    attachments_meta: list[dict] = Field(default_factory=list)


class RoutingSafety(BaseModel):
    model_config = ConfigDict(strict=True, extra="allow")

    is_blocked: bool
    block_reason: str | None
    language: str | None


class RoutingResult(BaseModel):
    model_config = ConfigDict(strict=True)

    first_queue: Literal["L1", "L2", "HITL"]
    requires_hitl_review: bool
    requires_human_confirmation: bool
    reason: str = Field(min_length=1)
    normalized_text: str
    classification: dict | None
    safety: RoutingSafety
    needs_clarification: bool = False
    clarification_question: str | None = None
