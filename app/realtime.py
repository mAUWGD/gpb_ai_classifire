import asyncio
import json
import logging
from typing import Any

import psycopg
from fastapi import WebSocket
from sqlalchemy import Text, bindparam, select, text
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.orm import Session

from .client_auth import session_client_id
from .config import DATABASE_URL
from .db import SessionLocal
from .models import Conversation, Message, Request
from .pipeline.masking import mask_pii
from .schemas import ClientRequestResult

CHANNEL = "conversation_events"
NOTIFY_LIMIT_BYTES = 7500  # лимит pg_notify 8000 байт, оставляем запас
SEND_TIMEOUT_S = 2.0
MAX_SUBSCRIPTIONS = 20
log = logging.getLogger("realtime")


def _event_payload(event: dict[str, Any]) -> str:
    payload = json.dumps(event, ensure_ascii=False)
    if len(payload.encode("utf-8")) > NOTIFY_LIMIT_BYTES:
        raise ValueError("событие больше лимита NOTIFY: уберите из него тексты и результаты")
    return payload


def emit(db: Session, event: dict[str, Any]) -> None:
    """Вызывать внутри транзакции. NOTIFY уходит только при commit, при откате его не будет."""
    db.execute(text("SELECT pg_notify(:ch, :payload)"), {"ch": CHANNEL, "payload": _event_payload(event)})


def emit_many(db: Session, events: list[dict[str, Any]]) -> None:
    if events:
        statement = text("SELECT pg_notify(:ch, payload) FROM unnest(:events) AS items(payload)")
        db.execute(statement.bindparams(bindparam("events", type_=ARRAY(Text))),
                   {"ch": CHANNEL, "events": [_event_payload(event) for event in events]}).all()


def _public(event: dict[str, Any]) -> dict[str, Any]:
    # client_id нужен только для маршрутизации внутри сервера, клиенту его не отправляем
    return {k: v for k, v in event.items() if k != "client_id"}


def _client_result(result: dict[str, Any] | None) -> dict[str, Any]:
    payload = ClientRequestResult.model_validate(result or {}).model_dump(exclude_unset=True)
    if payload.get("reply"):
        payload["reply"]["text"] = mask_pii(payload["reply"]["text"])
    if payload.get("clarify_question"):
        payload["clarify_question"] = mask_pii(payload["clarify_question"])
    return payload


def load_request_result(request_id: str) -> dict[str, Any] | None:
    with SessionLocal() as db:
        req = db.get(Request, request_id)
        return _client_result(req.result) if req else None


def _session_active(token: str, client_id: str) -> bool:
    with SessionLocal() as db:
        return session_client_id(db, token) == client_id


class Hub:
    """Соединения и подписки в памяти этого процесса."""

    def __init__(self) -> None:
        self._conns: dict[WebSocket, dict[str, Any]] = {}

    def register(self, ws: WebSocket, client_id: str, token: str | None = None) -> None:
        self._conns[ws] = {"client_id": client_id, "conversations": set(), "token": token}

    def unregister(self, ws: WebSocket) -> None:
        self._conns.pop(ws, None)

    def subscribe(self, ws: WebSocket, conversation_id: str) -> None:
        self._conns[ws]["conversations"].add(conversation_id)

    def unsubscribe(self, ws: WebSocket, conversation_id: str) -> None:
        self._conns[ws]["conversations"].discard(conversation_id)

    def subscription_count(self, ws: WebSocket) -> int:
        return len(self._conns[ws]["conversations"])

    async def _send(self, ws: WebSocket, payload: dict[str, Any]) -> None:
        try:
            state = self._conns.get(ws)
            if state is None:
                return
            if state["token"] and not await asyncio.to_thread(_session_active, state["token"], state["client_id"]):
                self.unregister(ws)
                return
            await asyncio.wait_for(ws.send_json(payload), timeout=SEND_TIMEOUT_S)
        except Exception:  # зависший или закрытый клиент не должен тормозить остальных
            self.unregister(ws)

    async def dispatch(self, event: dict[str, Any]) -> None:
        targets = [
            ws for ws, state in list(self._conns.items())
            if state["client_id"] == event.get("client_id")
            and event.get("conversation_id") in state["conversations"]
        ]
        if not targets:
            return
        payload = _public(event)
        if event.get("type") == "request.updated":
            payload["result"] = await asyncio.to_thread(load_request_result, event["request_id"])
        await asyncio.gather(*(self._send(ws, payload) for ws in targets))


hub = Hub()


def _dsn() -> str:
    return DATABASE_URL.replace("postgresql+psycopg://", "postgresql://", 1)


async def listen_forever() -> None:
    """Фоновая задача процесса: слушает NOTIFY и раздаёт события подписчикам."""
    while True:
        try:
            async with await psycopg.AsyncConnection.connect(_dsn(), autocommit=True) as conn:
                await conn.execute(f"LISTEN {CHANNEL}")
                async for note in conn.notifies():
                    try:
                        await hub.dispatch(json.loads(note.payload))
                    except Exception:
                        log.exception("не удалось разослать событие, пропускаем")
        except asyncio.CancelledError:
            raise
        except Exception:
            log.exception("LISTEN соединение потеряно, повтор через 2 с")
            await asyncio.sleep(2)


def load_snapshot(client_id: str, conversation_id: str) -> dict[str, Any] | None:
    """Текущее состояние треда. Отдаётся при подписке, чтобы не потерять события при переподключении."""
    with SessionLocal() as db:
        conv = db.get(Conversation, conversation_id)
        if conv is None or conv.client_id != client_id:
            return None
        msgs = db.scalars(
            select(Message)
            .where(Message.conversation_id == conversation_id)
            .order_by(Message.created_at.desc())
            .limit(50)
        ).all()
        reqs = db.scalars(
            select(Request)
            .where(Request.conversation_id == conversation_id)
            .order_by(Request.created_at.desc())
            .limit(20)
        ).all()
        return {
            "conversation_id": conv.id,
            "messages": [
                {
                    "id": m.id,
                    "author": m.author,
                    "text": m.text if m.author == "client" else mask_pii(m.text),
                    "ticket_id": m.ticket_id,
                    "created_at": m.created_at.isoformat(),
                }
                for m in reversed(msgs)
            ],
            "requests": [
                {
                    "request_id": r.request_id,
                    "status": r.status,
                    "decision": r.decision,
                    "result": _client_result(r.result),
                }
                for r in reqs
            ],
        }
