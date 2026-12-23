"""Регрессионные проверки найденных ошибок. Каждая проверка воспроизводит конкретный баг.
Запускать на чистой базе БЕЗ воркера (скрипт сам выступает воркером). Нужен API на 8000 с ADMIN_BOOTSTRAP_TOKEN=dev-bootstrap."""

import asyncio
import json
import os
import re
import sys
import time
import uuid

import httpx
from sqlalchemy import func, select

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from app.crm_client import CrmClient, CrmUnavailable  # noqa: E402
from app.db import SessionLocal  # noqa: E402
from app.models import Message, Ticket  # noqa: E402
from app.pipeline import worker as W  # noqa: E402
from app.pipeline.contract import AgentResponse  # noqa: E402
from app.pipeline.policy import decide  # noqa: E402
from app.realtime import Hub  # noqa: E402
from app.schemas import RequestIn  # noqa: E402
from app.service import accept_request  # noqa: E402

BASE = "http://127.0.0.1:8000"
RUN = uuid.uuid4().hex[:6]
RESULTS: list[bool] = []
STATE: dict = {}


def record(code: str, name: str, ok: bool, detail: str = "") -> None:
    print(("PASS " if ok else "FAIL ") + f"{code} {name}" + (f"  [{detail}]" if detail and not ok else ""))
    RESULTS.append(ok)


def resp(**kw) -> AgentResponse:
    base = dict(
        category="cards", subcategory="card_status", complexity="simple", priority="normal",
        intents=["card_status"], confidence=0.93, tone="neutral", safety_flags=[], entities={},
        summary="Резюме", needs_clarification=False,
        reply={"text": "ok", "sources": ["cards_v1"], "grounding": 0.9},
        versions={"model": "m", "prompt": "p", "taxonomy": "t"},
    )
    base.update(kw)
    return AgentResponse.model_validate(base)


def claim_for(req_id: str):
    """Забирает именно наш запрос. Чужие ожидающие (например, созданные HTTP-проверками) обрабатываем штатно."""
    for _ in range(50):
        claim = W.claim_one()
        assert claim is not None, "очередь пуста, запрос не найден"
        if claim.request_id == req_id:
            return claim
        with SessionLocal() as db:
            other = W._load(db, claim.request_id)
        default = resp()
        with SessionLocal() as db:
            W._execute(db, other, decide(default, None, None, False), default, None, False, 1, 1)
            db.commit()
    raise AssertionError("запрос не найден за 50 шагов")


def run_once(req_id: str, response: AgentResponse | None, agent_err: str | None = None):
    claim_for(req_id)
    with SessionLocal() as db:
        data = W._load(db, req_id)
    decision = decide(response, agent_err, None, data["repeat_clarify"])
    with SessionLocal() as db:
        W._execute(db, data, decision, response, agent_err, False, 1, 1)
        db.commit()
    return data, decision


def new_request(client: str, text: str, conv: str | None = None, **kw):
    with SessionLocal() as db:
        return accept_request(db, client, RequestIn(channel="web_chat", text=text, **kw), f"r-{uuid.uuid4().hex[:10]}", conv)


def b1() -> None:
    req = new_request(f"CLI-11{RUN[:4].replace('a', '1')}", "статус карты")
    long_reply = "я" * 4000  # 8000 байт UTF-8, лимит pg_notify 8000 байт
    try:
        run_once(req.request_id, resp(reply={"text": long_reply, "sources": ["cards_v1"], "grounding": 0.9}))
        record("B1", "длинный ответ не ломает NOTIFY", True)
    except Exception as exc:  # noqa: BLE001
        record("B1", "длинный ответ не ломает NOTIFY", False, type(exc).__name__ + ": " + str(exc)[:80])
        W.claim_one  # noqa: B018


def b2() -> None:
    client = "CLI-222222"
    first = new_request(client, "Меня обманули мошенники")
    flagged = resp(category="fraud", subcategory="fraud_report", complexity="escalation", priority="critical",
                   safety_flags=["fraud"], reply=None)
    run_once(first.request_id, flagged)
    second = new_request(client, "Они снова написали", first.conversation_id)
    run_once(second.request_id, flagged)
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(Ticket).where(Ticket.conversation_id == first.conversation_id))
        STATE["ticket"] = db.scalar(select(Ticket.id).where(Ticket.conversation_id == first.conversation_id))
    record("B2", "повторное сообщение не создаёт второй тикет", n == 1, f"тикетов: {n}")


def b3() -> None:
    req = new_request("CLI-333333", "статус карты")
    claim_for(req.request_id)
    with SessionLocal() as db:
        data = W._load(db, req.request_id)
    r = resp()
    decision = decide(r, None, None, False)
    for _ in range(2):  # воркер завис, аренда истекла, запрос обработали дважды
        with SessionLocal() as db:
            W._execute(db, data, decision, r, None, False, 1, 1)
            db.commit()
    with SessionLocal() as db:
        n = db.scalar(select(func.count()).select_from(Message).where(
            Message.conversation_id == data["conversation_id"], Message.author == "agent"))
    record("B3", "повторное исполнение не дублирует ответ клиенту", n == 1, f"ответов агента: {n}")


def b4_b5_b6_b12() -> None:
    with httpx.Client(base_url=BASE, timeout=10) as http:
        boot = {"Authorization": "Bearer dev-bootstrap"}
        r = http.post("/v1/admin/users", headers=boot, json={"name": "   ", "role": "demo"})
        record("B4", "пустое имя после trim даёт 400, а не 500", r.status_code == 400, f"код {r.status_code}")

        r = http.get("/v1/no-such-route")
        record("B5", "неизвестный маршрут в формате ошибок контракта", r.status_code == 404 and "error" in r.json(),
               r.text[:60])

        h = {"X-Client-Id": "CLI-444444", "Idempotency-Key": f"same-{RUN}"}
        http.post("/v1/requests", headers=h, json={"channel": "web_chat", "text": "первый текст"})
        r = http.post("/v1/requests", headers=h, json={"channel": "web_chat", "text": "совсем другой текст"})
        record("B6", "тот же Idempotency-Key с другим телом даёт 409", r.status_code == 409, f"код {r.status_code}")

        if STATE.get("ticket"):
            lead = {"Authorization": "Bearer dev-lead"}
            http.post(f"/v1/tickets/{STATE['ticket']}/actions", headers=lead,
                      json={"action": "card_block", "params": {"card": "4276 1234 5678 9012"}, "confirmed": True})
            detail = http.get(f"/v1/tickets/{STATE['ticket']}", headers=lead).text
            record("B12", "номер карты в параметрах действия маскируется", "4276" not in detail)


def b7() -> None:
    meta = [{"filename": "scan.pdf", "mime_type": "application/pdf", "size_bytes": 10, "source": "email_attachment"}]
    req = new_request("CLI-555555", "см. вложение", attachments_meta=meta)
    claim_for(req.request_id)
    with SessionLocal() as db:
        data = W._load(db, req.request_id)
    payload = W._agent_payload(data, None)
    record("B7", "метаданные вложений доходят до агента",
           len(data.get("attachments_meta", [])) == 1 and len(payload.get("attachments_meta", [])) == 1)
    run_done = resp()
    with SessionLocal() as db:
        W._execute(db, data, decide(run_done, None, None, False), run_done, None, False, 1, 1)
        db.commit()


def b8() -> None:
    transport = httpx.MockTransport(lambda request: httpx.Response(200, json={"client_id": "CLI-1"}))
    crm = CrmClient(base_url="http://crm", transport=transport)
    try:
        crm.get_context("CLI-1")
        record("B8", "битый ответ CRM даёт деградацию", False, "исключения не было")
    except CrmUnavailable:
        record("B8", "битый ответ CRM даёт деградацию", True)
    except Exception as exc:  # noqa: BLE001
        record("B8", "битый ответ CRM даёт деградацию", False, type(exc).__name__)


def b9() -> None:
    bad = []
    for path in ("stubs/crm/Dockerfile", "stubs/agent/Dockerfile"):
        for line in open(os.path.join(ROOT, path), encoding="utf-8"):
            unquoted = re.sub(r'"[^"]*"|\'[^\']*\'', "", line)
            if line.startswith("RUN") and ">=" in unquoted:
                bad.append(path)
    record("B9", "в Dockerfile нет неэкранированных >= (иначе оболочка делает перенаправление)", not bad, str(bad))


def b10() -> None:
    class Slow:
        async def send_json(self, data):
            await asyncio.sleep(10)

    async def go() -> float:
        hub = Hub()
        ws = Slow()
        hub.register(ws, "c")
        hub.subscribe(ws, "conv")
        started = time.monotonic()
        await hub.dispatch({"client_id": "c", "conversation_id": "conv", "type": "message.created"})
        return time.monotonic() - started

    elapsed = asyncio.run(go())
    record("B10", "зависший WebSocket-клиент не блокирует рассылку", elapsed < 5, f"{elapsed:.1f} с")


def b11() -> None:
    d = decide(resp(complexity="escalation", priority="low", reply=None), None, None, False)
    record("B11", "эскалация по сложности не получает низкий приоритет", d.priority in ("high", "critical"), d.priority)


def main() -> None:
    for fn in (b1, b2, b3, b4_b5_b6_b12, b7, b8, b9, b10, b11):
        try:
            fn()
        except Exception as exc:  # noqa: BLE001
            record(fn.__name__.upper(), "проверка не выполнилась", False, f"{type(exc).__name__}: {str(exc)[:100]}")
    failed = RESULTS.count(False)
    print(f"\n{len(RESULTS) - failed} прошло, {failed} упало")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
