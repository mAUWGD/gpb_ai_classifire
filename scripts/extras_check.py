"""Проверка SLA-наблюдателя, статистики и демо-клиентов. Нужны схемы 001-004, API с DEMO_MODE=1, воркер, заглушки."""

import sys
import time
import uuid

import httpx
from sqlalchemy import text

sys.path.insert(0, __import__("os").path.dirname(__import__("os").path.dirname(__import__("os").path.abspath(__file__))))

from app.db import SessionLocal  # noqa: E402
from app.sla import sweep  # noqa: E402

BASE = "http://127.0.0.1:8000"
C = {"X-Client-Id": "CLI-237683"}
OP = {"Authorization": "Bearer dev-operator"}
DEMO = {"Authorization": "Bearer dev-demo"}


def check(name: str, ok: bool) -> None:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        sys.exit(1)


def main() -> None:
    run = uuid.uuid4().hex[:8]
    with httpx.Client(base_url=BASE, timeout=10) as http:
        r = http.post("/v1/requests", headers={**C, "Idempotency-Key": f"x-{run}"},
                      json={"channel": "web_chat", "text": "Верните комиссию, смените тариф и объясните, почему нет кэшбэка"})
        req_id = r.json()["request_id"]
        status = {}
        for _ in range(60):
            status = http.get(f"/v1/requests/{req_id}", headers=C).json()
            if status["status"] == "done":
                break
            time.sleep(0.5)
        ticket_id = status["ticket_id"]
        before = http.get(f"/v1/tickets/{ticket_id}", headers=OP).json()
        check(f"тикет L2 создан, приоритет {before['priority']}, SLA не нарушен", before["sla_breached"] is False)

        with SessionLocal() as db:
            db.execute(text("UPDATE tickets SET sla_due_at = now() - interval '1 minute' WHERE id = :i"), {"i": ticket_id})
            db.commit()
        check("наблюдатель нашёл просроченный тикет", sweep() >= 1)
        after = http.get(f"/v1/tickets/{ticket_id}", headers=OP).json()
        check("приоритет повышен на уровень", after["priority"] == "critical" and before["priority"] == "high")
        check("отметка о нарушении SLA", after["sla_breached"] is True)
        check("событие sla_breach в карточке", any(e["type"] == "sla_breach" for e in after["events"]))
        check("повторный запуск не трогает отмеченные тикеты", sweep() == 0)

        stats = http.get("/v1/stats", headers=DEMO)
        check("статистика доступна демо-роли", stats.status_code == 200)
        body = stats.json()
        print("stats:", {k: body[k] for k in ("total", "decisions", "containment", "latency_ms_p50", "cost_usd_avg")})
        check("в статистике есть обработанные запросы", body["total"] >= 1 and len(body["by_category"]) >= 1)
        check("статистика закрыта для оператора", http.get("/v1/stats", headers=OP).status_code == 403)

        clients = http.get("/v1/demo/clients")
        check("демо-клиенты в режиме демо", clients.status_code == 200 and
              any(c["client_id"] == "CLI-237683" for c in clients.json()["items"]))
    print("EXTRAS CHECKS PASSED")


if __name__ == "__main__":
    main()
