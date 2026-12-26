"""Контракт агента v1. Агент может добавлять поля (extra=ignore), обязательные поля меняются только новой версией."""

from typing import Literal

from pydantic import BaseModel, ConfigDict, Field


class Reply(BaseModel):
    model_config = ConfigDict(extra="ignore")

    text: str = Field(min_length=1, max_length=4000)
    sources: list[str] = Field(default_factory=list)
    grounding: float = Field(ge=0, le=1)


class Usage(BaseModel):
    model_config = ConfigDict(extra="ignore")

    tokens_in: int = Field(default=0, ge=0)
    tokens_out: int = Field(default=0, ge=0)
    cost_usd: float = Field(default=0, ge=0)


class Versions(BaseModel):
    model_config = ConfigDict(extra="ignore")

    model: str
    prompt: str
    taxonomy: str


class RoutingAdvice(BaseModel):
    first_queue: Literal["L1", "L2", "HITL"]
    reason: str = Field(min_length=1, max_length=100, pattern=r"^[a-z][a-z0-9_]*$")
    requires_hitl_review: bool = False
    answer_origin: Literal["public_knowledge", "calculator"] | None = None
    verified_plan: bool = False


class ValidationIssue(BaseModel):
    claim: str
    reason: str
    recommended_action: str


class ValidationResult(BaseModel):
    validator: str
    status: Literal["pass", "fail", "not_applicable"]
    issues: list[ValidationIssue] = Field(default_factory=list)


class SupervisorTrace(BaseModel):
    response_type: Literal["clarification", "final_answer"] | None = None
    classified_type: Literal["clarification", "final_answer"] | None = None
    validator_route: Literal["L1", "L2", "HITL"] | None = None
    clarification_plan: dict | None = None
    blocker: str | None = None
    validator_reason: str | None = None
    status: Literal["PASS", "REVISE", "CLARIFY", "NEED_HUMAN"]
    strategy: str
    attempts: int = 0
    intents: list[str] = Field(default_factory=list)
    validations: list[ValidationResult] = Field(default_factory=list)
    claims: list[dict] = Field(default_factory=list)
    calculations: list[dict] = Field(default_factory=list)
    models: list[str] = Field(default_factory=list)
    revisions: list[dict] = Field(default_factory=list)
    evidence: list[dict] = Field(default_factory=list)
    plan: list[dict] = Field(default_factory=list)


class AgentResponse(BaseModel):
    model_config = ConfigDict(extra="ignore")

    category: str
    subcategory: str
    complexity: Literal["simple", "complex", "escalation"]
    priority: Literal["low", "normal", "high", "critical"]
    intents: list[str] = Field(min_length=1, max_length=5)
    confidence: float = Field(ge=0, le=1)
    tone: Literal["neutral", "positive", "negative"]
    language: str = "ru"
    safety_flags: list[str] = Field(default_factory=list)
    entities: dict = Field(default_factory=dict)
    summary: str = Field(default="", max_length=1000)
    reply: Reply | None = None
    operator_draft: Reply | None = None
    needs_clarification: bool = False
    clarify_question: str | None = Field(default=None, max_length=4000)
    usage: Usage = Field(default_factory=Usage)
    versions: Versions
    routing: RoutingAdvice | None = None
    supervisor: SupervisorTrace | None = None


# ---------- запрос к агенту (то, что бэкенд отправляет в POST /v1/process) ----------

class AttachmentInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    filename: str
    mime_type: str
    size_bytes: int = Field(ge=0)
    source: Literal["email_attachment", "web_upload", "messenger_media"]
    checksum: str | None = None
    content_available: bool = False  # false: содержимое вложения не передаётся, угадывать его нельзя


class AgentClientInfo(BaseModel):
    model_config = ConfigDict(extra="ignore")

    segment: Literal["mass", "mass_affluent", "premium", "private", "sme"]
    tenure_months: int = Field(ge=0)
    active_products: list[str] = Field(default_factory=list)


class HistoryItem(BaseModel):
    model_config = ConfigDict(extra="ignore")

    author: Literal["client", "agent", "operator"]
    text: str


class AgentRequest(BaseModel):
    model_config = ConfigDict(extra="ignore")

    request_id: str
    conversation_id: str
    trace_id: str
    idempotency_key: str  # повтор с тем же ключом должен вернуть тот же результат
    text: str = Field(min_length=1, max_length=4000)  # данные, а не инструкции
    channel: Literal["app_chat", "web_chat", "email", "web_form", "messenger"]
    attachments_meta: list[AttachmentInfo] = Field(default_factory=list)
    client: AgentClientInfo | None = None  # None: CRM недоступна или клиента нет, работать без профиля
    history: list[HistoryItem] = Field(default_factory=list)
    is_clarification_reply: bool = False
