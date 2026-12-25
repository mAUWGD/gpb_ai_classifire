from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator

Channel = Literal["app_chat", "web_chat", "email", "web_form", "messenger"]


class AttachmentMeta(BaseModel):
    model_config = ConfigDict(extra="forbid")

    filename: str = Field(max_length=200)
    mime_type: str = Field(max_length=100)
    size_bytes: int = Field(ge=0)
    source: Literal["email_attachment", "web_upload", "messenger_media"]
    checksum: str | None = Field(default=None, max_length=100)
    content_available: bool = False


class RequestIn(BaseModel):
    # extra="ignore": client_id из тела игнорируется, личность задаёт заголовок шлюза
    model_config = ConfigDict(extra="ignore")

    channel: Channel
    text: str = Field(min_length=1, max_length=4000)
    external_thread_id: str | None = Field(default=None, max_length=200)
    channel_message_id: str | None = Field(default=None, max_length=200)
    attachments_meta: list[AttachmentMeta] = Field(default_factory=list, max_length=10)
    timestamp: datetime | None = None  # принимаем, но время фиксирует сервер

    @field_validator("text")
    @classmethod
    def strip_text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Текст пустой")
        return v


class Accepted(BaseModel):
    request_id: str
    conversation_id: str
    status: str


class ClientReply(BaseModel):
    text: str


class ClientRequestResult(BaseModel):
    classification: dict | None = None
    reply: ClientReply | None = None
    ticket_id: str | None = None
    clarify_question: str | None = None
    escalation_reason: str | None = None
    handoff_reason: str | None = None
    sources: list[str] = Field(default_factory=list)


class RequestStatusOut(ClientRequestResult):
    request_id: str
    conversation_id: str
    status: str
    decision: str | None = None


class ReplyIn(BaseModel):
    text: str = Field(min_length=1, max_length=4000)
    close: bool = False

    @field_validator("text")
    @classmethod
    def strip_text(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("Текст пустой")
        return v


class ActionIn(BaseModel):
    action: str = Field(max_length=40)
    params: dict = Field(default_factory=dict)
    confirmed: bool = False


class StatusIn(BaseModel):
    status: str = Field(max_length=30)


class FeedbackIn(BaseModel):
    helpful: bool
    comment: str | None = Field(default=None, max_length=500)


UserRole = Literal["operator_l2", "operator_l2_lead", "demo", "admin"]
ClientSegment = Literal["mass", "mass_affluent", "premium", "private", "sme"]


def _strip_required(v: str | None) -> str | None:
    if v is None:
        return None
    v = v.strip()
    if not v:
        raise ValueError("Имя пустое")
    return v


class UserCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    user_id: str | None = Field(default=None, max_length=40)
    name: str = Field(min_length=1, max_length=80)
    role: UserRole

    _strip_name = field_validator("name")(_strip_required)


class UserPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str | None = Field(default=None, min_length=1, max_length=80)
    role: UserRole | None = None
    is_active: bool | None = None

    _strip_name = field_validator("name")(_strip_required)


class ClientCreateIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_id: str = Field(pattern=r"^CLI-[0-9]{1,12}$")
    client_name: str = Field(min_length=1, max_length=80)
    client_segment: ClientSegment
    tenure_months: int = Field(ge=0, le=1200)
    active_products: list[str] = Field(default_factory=list, max_length=20)


class ClientPatchIn(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_name: str | None = Field(default=None, min_length=1, max_length=80)
    client_segment: ClientSegment | None = None
    tenure_months: int | None = Field(default=None, ge=0, le=1200)
    active_products: list[str] | None = Field(default=None, max_length=20)
