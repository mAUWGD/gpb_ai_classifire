from datetime import timedelta

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .config import CONVERSATION_WINDOW_HOURS
from .errors import ApiError
from .realtime import emit
from .models import Conversation, Message, Request, new_id, utcnow
from .schemas import RequestIn

MAX_ATTEMPTS = 2


def accept_request(
    db: Session,
    client_id: str,
    body: RequestIn,
    idem_key: str | None,
    conversation_id: str | None = None,
) -> Request:
    """Сохраняет сообщение и ставит запрос в pending. Агент здесь не вызывается."""
    for attempt in range(MAX_ATTEMPTS):
        try:
            duplicate = _find_duplicate(db, client_id, body.channel, body.channel_message_id, idem_key)
            if duplicate is not None:
                original = db.get(Message, duplicate.message_id)
                conv = db.get(Conversation, duplicate.conversation_id) if body.external_thread_id else None
                if (
                    original is None
                    or original.text != body.text
                    or duplicate.channel != body.channel
                    or duplicate.channel_message_id != body.channel_message_id
                    or (original.attachments_meta or []) != [item.model_dump() for item in body.attachments_meta]
                    or (conversation_id and duplicate.conversation_id != conversation_id)
                    or (body.external_thread_id and (conv is None or conv.external_thread_id != body.external_thread_id))
                ):
                    raise ApiError(
                        409, "conflict", "Ключ идемпотентности уже использован для другого сообщения",
                        {"reason": "idempotency_mismatch"},
                    )
                return duplicate

            conv = _resolve_conversation(db, client_id, body, conversation_id)
            db.flush()

            now = utcnow()
            conv.last_message_at = now
            message = Message(
                id=new_id("msg"),
                conversation_id=conv.id,
                author="client",
                text=body.text,
                attachments_meta=[a.model_dump() for a in body.attachments_meta],
                created_at=now,
            )
            db.add(message)
            db.flush()

            req = Request(
                request_id=new_id("REQ"),
                client_id=client_id,
                conversation_id=conv.id,
                message_id=message.id,
                channel=body.channel,
                channel_message_id=body.channel_message_id,
                idempotency_key=idem_key,
                status="pending",
                attempts=0,
                created_at=now,
            )
            db.add(req)
            emit(
                db,
                {
                    "type": "message.created",
                    "client_id": client_id,
                    "conversation_id": conv.id,
                    "message_id": message.id,
                    "request_id": req.request_id,
                    "author": "client",
                },
            )
            db.commit()
            return req
        except IntegrityError as exc:
            db.rollback()
            # Повтор только при нарушении уникальности (параллельный дубль выиграл гонку).
            # Любая другая ошибка целостности — баг, её не маскируем.
            if getattr(exc.orig, "sqlstate", None) != "23505":
                raise
            if attempt == MAX_ATTEMPTS - 1:
                raise ApiError(409, "conflict", "Конфликт одновременных запросов, повторите")
    raise ApiError(500, "internal_error", "Не удалось сохранить запрос")


def _find_duplicate(
    db: Session,
    client_id: str,
    channel: str,
    channel_message_id: str | None,
    idem_key: str | None,
) -> Request | None:
    if idem_key:
        found = db.scalar(
            select(Request).where(Request.client_id == client_id, Request.idempotency_key == idem_key)
        )
        if found is not None:
            return found
    if channel_message_id:
        found = db.scalar(
            select(Request).where(
                Request.client_id == client_id,
                Request.channel == channel,
                Request.channel_message_id == channel_message_id,
            )
        )
        if found is not None:
            return found
    return None


def _resolve_conversation(
    db: Session,
    client_id: str,
    body: RequestIn,
    conversation_id: str | None,
) -> Conversation:
    now = utcnow()

    # 1. Явный conversation_id: только свой тред, и только в окне
    if conversation_id:
        conv = db.get(Conversation, conversation_id, with_for_update=True)
        if conv is None or conv.client_id != client_id:
            raise ApiError(404, "not_found", "Обращение не найдено")
        if conv.channel != body.channel:
            raise ApiError(409, "conflict", "Канал сообщения отличается от канала диалога",
                           {"reason": "channel_mismatch"})
        if now - conv.last_message_at > timedelta(hours=CONVERSATION_WINDOW_HOURS):
            raise ApiError(409, "conflict", "Обращение закрыто", {"reason": "conversation_closed"})
        return conv

    # 2. Известный тред канала: продолжаем его, окно здесь не проверяем (решение записано в README)
    if body.external_thread_id:
        conv = db.scalar(
            select(Conversation).where(
                Conversation.client_id == client_id,
                Conversation.channel == body.channel,
                Conversation.external_thread_id == body.external_thread_id,
            ).with_for_update()
        )
        if conv is not None:
            return conv

    # 3. Иначе новое обращение, id генерирует сервер
    conv = Conversation(
        id=new_id("conv"),
        client_id=client_id,
        channel=body.channel,
        external_thread_id=body.external_thread_id,
        created_at=now,
        last_message_at=now,
    )
    db.add(conv)
    return conv
