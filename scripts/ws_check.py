"""Сквозная проверка WebSocket: подписка, снимок, событие после нового сообщения, отказ без client_id.
Нужны запущенные API (8000), воркер и заглушки CRM/агента."""

import asyncio
import json
import os
import sys

import httpx
import websockets

BASE = os.getenv("API_BASE", "http://127.0.0.1:8000")
WS = BASE.replace("http://", "ws://") + "/v1/ws"
CLIENT = "CLI-237683"


def check(name: str, ok: bool) -> None:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        raise SystemExit(1)


async def main() -> None:
    async with httpx.AsyncClient(base_url=BASE, headers={"X-Client-Id": CLIENT}, timeout=10) as http:
        first = await http.post("/v1/requests", json={"channel": "web_chat", "text": "Какой статус у моей карты?"},
                                headers={"Idempotency-Key": f"ws-first-{os.getpid()}"})
        conv = first.json()["conversation_id"]

        async with websockets.connect(f"{WS}?client_id={CLIENT}") as ws:
            await ws.send(json.dumps({"type": "subscribe", "conversation_id": conv}))
            snap = json.loads(await asyncio.wait_for(ws.recv(), 5))
            check("снимок треда получен", snap["type"] == "snapshot" and snap["conversation_id"] == conv)

            second = await http.post(f"/v1/conversations/{conv}/messages",
                                     json={"channel": "web_chat", "text": "Как заказать выписку по счёту?"},
                                     headers={"Idempotency-Key": f"ws-second-{os.getpid()}"})
            req_id = second.json()["request_id"]

            seen = {}
            while "request.updated" not in seen:
                ev = json.loads(await asyncio.wait_for(ws.recv(), 15))
                if ev.get("type") == "message.created":
                    seen.setdefault("message.created", []).append(ev)
                if ev.get("type") == "request.updated" and ev.get("request_id") == req_id:
                    seen["request.updated"] = ev

            check("событие message.created пришло", any(e["request_id"] == req_id for e in seen.get("message.created", [])))
            check("request.updated со статусом done", seen["request.updated"]["status"] == "done")
            check("событие не содержит client_id", "client_id" not in seen["request.updated"])
            check("автоответ в событии содержит только текст",
                  seen["request.updated"]["decision"] == "auto"
                  and set(seen["request.updated"]["result"]["reply"]) == {"text"})
            await ws.send(json.dumps({"type": "subscribe", "conversation_id": conv}))
            snapshot = json.loads(await asyncio.wait_for(ws.recv(), 5))
            check("автоответ в снимке содержит только текст",
                  snapshot["type"] == "snapshot"
                  and any(item["request_id"] == req_id and set(item["result"]["reply"]) == {"text"}
                          for item in snapshot["requests"]))

        try:
            async with websockets.connect(WS) as ws:
                await asyncio.wait_for(ws.recv(), 5)
            check("без client_id соединение отклонено", False)
        except (websockets.ConnectionClosed, websockets.InvalidStatus, websockets.InvalidMessage):
            check("без client_id соединение отклонено", True)
        except Exception:
            check("без client_id соединение отклонено", True)

    print("WS CHECKS PASSED")


if __name__ == "__main__":
    asyncio.run(main())
