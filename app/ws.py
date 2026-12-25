import asyncio
import json

from fastapi import APIRouter, WebSocket, WebSocketDisconnect

from .client_auth import SESSION_COOKIE, demo_client_id, same_origin, session_client_id
from .db import SessionLocal
from .realtime import MAX_SUBSCRIPTIONS, hub, load_snapshot

MAX_MESSAGE_CHARS = 4096

router = APIRouter(prefix="/v1")


def _session_identity(token: str) -> str | None:
    with SessionLocal() as db:
        return session_client_id(db, token)


@router.websocket("/ws")
async def ws_endpoint(ws: WebSocket) -> None:
    if not same_origin(ws.headers.get("origin"), ws.headers.get("host")):
        await ws.close(code=1008)
        return
    token = ws.cookies.get(SESSION_COOKIE)
    client_id = await asyncio.to_thread(_session_identity, token) if token else demo_client_id(
        ws.headers.get("x-client-id") or ws.query_params.get("client_id")
    )
    if not client_id:
        await ws.close(code=1008, reason="authentication required")
        return

    await ws.accept()
    hub.register(ws, client_id, token)
    try:
        while True:
            raw = await ws.receive_text()
            if token and await asyncio.to_thread(_session_identity, token) != client_id:
                await ws.close(code=1008, reason="session expired")
                return
            if len(raw) > MAX_MESSAGE_CHARS:
                await ws.send_json({"type": "error", "code": "payload_too_large"})
                continue
            try:
                msg = json.loads(raw)
            except ValueError:
                await ws.send_json({"type": "error", "code": "validation_error"})
                continue

            if not isinstance(msg, dict):
                await ws.send_json({"type": "error", "code": "validation_error"})
                continue
            kind = msg.get("type")
            if kind == "ping":
                await ws.send_json({"type": "pong"})
            elif kind == "subscribe":
                conv_id = msg.get("conversation_id")
                if not isinstance(conv_id, str):
                    await ws.send_json({"type": "error", "code": "validation_error"})
                    continue
                # Сначала подписка, потом снимок: события в промежутке не потеряются.
                # Возможны дубли, клиент отбрасывает уже известные message_id.
                if hub.subscription_count(ws) >= MAX_SUBSCRIPTIONS:
                    await ws.send_json({"type": "error", "code": "too_many_subscriptions"})
                    continue
                hub.subscribe(ws, conv_id)
                snap = await asyncio.to_thread(load_snapshot, client_id, conv_id)
                if snap is None:
                    hub.unsubscribe(ws, conv_id)
                    await ws.send_json({"type": "error", "code": "not_found"})
                    continue
                await ws.send_json({"type": "snapshot", **snap})
            else:
                await ws.send_json({"type": "error", "code": "unknown_type"})
    except WebSocketDisconnect:
        pass
    finally:
        hub.unregister(ws)
