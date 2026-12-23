"""Сквозная проверка клиентского и операторского API против живых сервисов.
Нужны схемы 001-003, API (8000), воркер, заглушки CRM и агента."""

import sys
import time
import uuid

import httpx

BASE = "http://127.0.0.1:8000"
CLIENT = "CLI-237683"
OTHER = "CLI-000001"
OP = {"Authorization": "Bearer dev-operator"}
LEAD = {"Authorization": "Bearer dev-lead"}
DEMO = {"Authorization": "Bearer dev-demo"}


def check(name: str, ok: bool) -> None:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        sys.exit(1)


def main() -> None:
    run = uuid.uuid4().hex[:8]
    with httpx.Client(base_url=BASE, timeout=10) as http:
        c = {"X-Client-Id": CLIENT}
        r = http.post("/v1/requests", headers={**c, "Idempotency-Key": f"api-{run}"},
                      json={"channel": "web_chat", "text": "Меня пытаются обмануть, списали деньги мошенники"})
        check("приём обращения 202", r.status_code == 202)
        req_id, conv_id = r.json()["request_id"], r.json()["conversation_id"]

        status = {}
        for _ in range(60):
            status = http.get(f"/v1/requests/{req_id}", headers=c).json()
            if status["status"] == "done":
                break
            time.sleep(0.5)
        check("обработка завершена", status.get("status") == "done")
        check("эскалация создала тикет", status.get("ticket_id") is not None)
        ticket_id = status["ticket_id"]

        check("без токена оператора 401", http.get("/v1/tickets").status_code == 401)
        check("клиентский заголовок не даёт доступа к очереди",
              http.get("/v1/tickets", headers=c).status_code == 401)
        queue = http.get("/v1/tickets", params={"queue": "l2"}, headers=OP).json()["items"]
        check("тикет виден в очереди оператора", any(t["ticket_id"] == ticket_id for t in queue))
        check("карточка тикета открывается", http.get(f"/v1/tickets/{ticket_id}", headers=OP).status_code == 200)

        check("действие без подтверждения 400",
              http.post(f"/v1/tickets/{ticket_id}/actions", headers=LEAD,
                        json={"action": "card_block", "confirmed": False}).status_code == 400)
        check("действие оператором без прав 403",
              http.post(f"/v1/tickets/{ticket_id}/actions", headers=OP,
                        json={"action": "card_block", "confirmed": True}).status_code == 403)
        check("неизвестное действие 400",
              http.post(f"/v1/tickets/{ticket_id}/actions", headers=LEAD,
                        json={"action": "transfer_money", "confirmed": True}).status_code == 400)
        check("подтверждённое действие лидом 202",
              http.post(f"/v1/tickets/{ticket_id}/actions", headers=LEAD,
                        json={"action": "card_block", "params": {"card": "**** 3047"}, "confirmed": True}).status_code == 202)

        r = http.post(f"/v1/tickets/{ticket_id}/reply", headers=OP,
                      json={"text": "Карта заблокирована, проверьте приложение.", "close": False})
        check("ответ оператора 202", r.status_code == 202)
        conv = http.get(f"/v1/conversations/{conv_id}", headers=c).json()
        check("клиент видит ответ оператора в треде",
              any(m["author"] == "operator" for m in conv["messages"]))
        check("чужой клиент не видит тред",
              http.get(f"/v1/conversations/{conv_id}", headers={"X-Client-Id": OTHER}).status_code == 404)

        check("смена статуса на resolved 200",
              http.post(f"/v1/tickets/{ticket_id}/status", headers=OP, json={"status": "resolved"}).status_code == 200)
        check("обратная связь 201",
              http.post(f"/v1/requests/{req_id}/feedback", headers=c,
                        json={"helpful": True, "comment": "спасибо"}).status_code == 201)
        check("чужой клиент не может оставить обратную связь",
              http.post(f"/v1/requests/{req_id}/feedback", headers={"X-Client-Id": OTHER},
                        json={"helpful": False}).status_code == 404)

        trace = http.get(f"/v1/requests/{req_id}/trace", headers=DEMO)
        check("трейс доступен демо-роли", trace.status_code == 200 and len(trace.json()["steps"]) >= 3)
        check("трейс закрыт для оператора", http.get(f"/v1/requests/{req_id}/trace", headers=OP).status_code == 403)
    print("API CHECKS PASSED")


if __name__ == "__main__":
    main()
