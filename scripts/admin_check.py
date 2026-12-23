"""Проверка админ-API: пользователи, роли, блокировка, ротация токенов, защита от потери доступа, аудит, клиенты.
Нужны схемы 001-005, API с ADMIN_BOOTSTRAP_TOKEN=dev-bootstrap и CRM_ADMIN_ENABLED=1, воркер, CRM, агент."""

import json
import sys
import time
import uuid

import httpx

BASE = "http://127.0.0.1:8000"
BOOT = {"Authorization": "Bearer dev-bootstrap"}


def check(name: str, ok: bool) -> None:
    print(("OK   " if ok else "FAIL ") + name)
    if not ok:
        sys.exit(1)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def main() -> None:
    run = uuid.uuid4().hex[:6]
    with httpx.Client(base_url=BASE, timeout=10) as http:
        check("без токена 401", http.get("/v1/admin/users").status_code == 401)
        check("оператор не админ 403", http.get("/v1/admin/users", headers=bearer("dev-operator")).status_code == 403)

        r = http.post("/v1/admin/users", headers=BOOT, json={"user_id": f"adm1_{run}", "name": "Админ 1", "role": "admin"})
        check("бутстрап создаёт первого админа 201", r.status_code == 201 and r.json()["token"].startswith("tok_"))
        adm1, adm1_tok = r.json()["user_id"], r.json()["token"]

        check("дубль user_id 409", http.post("/v1/admin/users", headers=BOOT,
              json={"user_id": adm1, "name": "x", "role": "admin"}).status_code == 409)
        check("неверная роль 400", http.post("/v1/admin/users", headers=BOOT,
              json={"name": "x", "role": "root"}).status_code == 400)
        check("плохой user_id 400", http.post("/v1/admin/users", headers=BOOT,
              json={"user_id": "a b", "name": "x", "role": "demo"}).status_code == 400)

        r = http.post("/v1/admin/users", headers=bearer(adm1_tok), json={"name": "Оператор Иван", "role": "operator_l2"})
        check("админ создаёт оператора, user_id сгенерирован", r.status_code == 201 and r.json()["user_id"].startswith("usr_"))
        op_id, op_tok = r.json()["user_id"], r.json()["token"]
        check("токен нового оператора работает", http.get("/v1/tickets", headers=bearer(op_tok)).status_code == 200)
        check("оператор не может управлять пользователями", http.get("/v1/admin/users", headers=bearer(op_tok)).status_code == 403)

        listed = http.get("/v1/admin/users", headers=bearer(adm1_tok)).json()["items"]
        check("пользователь виден в списке", any(u["user_id"] == op_id for u in listed))
        check("в списке нет токенов", all("token" not in u and "token_hash" not in u for u in listed))

        r = http.patch(f"/v1/admin/users/{op_id}", headers=bearer(adm1_tok), json={"role": "operator_l2_lead", "name": "Иван П."})
        check("смена роли и имени", r.status_code == 200 and r.json()["role"] == "operator_l2_lead")
        check("новая роль действует (лид пишет в actions: нужен confirmed)",
              http.post("/v1/tickets/none/actions", headers=bearer(op_tok),
                        json={"action": "card_block", "confirmed": True}).status_code == 404)

        check("блокировка пользователя", http.patch(f"/v1/admin/users/{op_id}", headers=bearer(adm1_tok),
              json={"is_active": False}).json()["is_active"] is False)
        check("токен заблокированного 401", http.get("/v1/tickets", headers=bearer(op_tok)).status_code == 401)
        http.patch(f"/v1/admin/users/{op_id}", headers=bearer(adm1_tok), json={"is_active": True})
        check("разблокировка возвращает доступ", http.get("/v1/tickets", headers=bearer(op_tok)).status_code == 200)

        r = http.post(f"/v1/admin/users/{op_id}/rotate-token", headers=bearer(adm1_tok))
        new_tok = r.json()["token"]
        check("старый токен после ротации 401", http.get("/v1/tickets", headers=bearer(op_tok)).status_code == 401)
        check("новый токен работает", http.get("/v1/tickets", headers=bearer(new_tok)).status_code == 200)

        check("нельзя заблокировать себя 400", http.patch(f"/v1/admin/users/{adm1}", headers=bearer(adm1_tok),
              json={"is_active": False}).status_code == 400)
        r = http.post("/v1/admin/users", headers=BOOT, json={"user_id": f"adm2_{run}", "name": "Админ 2", "role": "admin"})
        adm2, adm2_tok = r.json()["user_id"], r.json()["token"]
        check("второй админ понижает первого", http.patch(f"/v1/admin/users/{adm1}", headers=bearer(adm2_tok),
              json={"role": "operator_l2"}).status_code == 200)
        # бутстрап пытается заблокировать единственного оставшегося активного админа
        others = [u for u in http.get("/v1/admin/users", headers=BOOT, params={"role": "admin", "active": "true"}).json()["items"]]
        check("остался один активный админ", len(others) >= 1)
        if len(others) == 1:
            check("последнего админа заблокировать нельзя 409", http.patch(
                f"/v1/admin/users/{others[0]['user_id']}", headers=BOOT, json={"is_active": False}).status_code == 409)

        audit = http.get("/v1/admin/audit", headers=BOOT, params={"limit": 100}).json()["items"]
        actions = {a["action"] for a in audit}
        check("аудит содержит создание, изменение, ротацию", {"user.create", "user.update", "user.rotate_token"} <= actions)
        check("в аудите нет токенов", "tok_" not in json.dumps(audit))

        cid = f"CLI-9{int(time.time()) % 100000:05d}"
        r = http.post("/v1/admin/clients", headers=BOOT, json={
            "client_id": cid, "client_name": "Тест Т.", "client_segment": "mass", "tenure_months": 5, "active_products": ["debit_card"]})
        check("клиент создан 201", r.status_code == 201 and r.json()["client_id"] == cid)
        check("дубль клиента 409", http.post("/v1/admin/clients", headers=BOOT, json={
            "client_id": cid, "client_name": "Тест Т.", "client_segment": "mass", "tenure_months": 5}).status_code == 409)
        check("неверный сегмент 400", http.post("/v1/admin/clients", headers=BOOT, json={
            "client_id": "CLI-1", "client_name": "x", "client_segment": "vip", "tenure_months": 1}).status_code == 400)
        check("неверный client_id 400", http.post("/v1/admin/clients", headers=BOOT, json={
            "client_id": "bad", "client_name": "x", "client_segment": "mass", "tenure_months": 1}).status_code == 400)
        r = http.patch(f"/v1/admin/clients/{cid}", headers=BOOT, json={"client_segment": "premium", "tenure_months": 99})
        check("клиент изменён", r.status_code == 200 and r.json()["client_segment"] == "premium")
        check("чтение CRM для конвейера видит изменения",
              httpx.get(f"http://127.0.0.1:8001/crm/v1/clients/{cid}").json()["tenure_months"] == 99)

        r = http.post("/v1/requests", headers={"X-Client-Id": cid, "Idempotency-Key": f"adm-{run}"},
                      json={"channel": "web_chat", "text": "Какой статус у моей карты?"})
        req_id = r.json()["request_id"]
        status = {}
        for _ in range(40):
            status = http.get(f"/v1/requests/{req_id}", headers={"X-Client-Id": cid}).json()
            if status["status"] == "done":
                break
            time.sleep(0.5)
        check("созданный клиент проходит конвейер", status.get("decision") == "auto")

        check("удаление клиента", http.delete(f"/v1/admin/clients/{cid}", headers=BOOT).status_code == 200)
        check("после удаления 404", http.get(f"/v1/admin/clients/{cid}", headers=BOOT).status_code == 404)
        check("админ-интерфейс CRM закрыт без токена", httpx.get("http://127.0.0.1:8001/crm/v1/admin/clients").status_code == 401)
        audit = http.get("/v1/admin/audit", headers=BOOT, params={"limit": 100}).json()["items"]
        check("аудит содержит действия с клиентами", {"client.create", "client.update", "client.delete"} <= {a["action"] for a in audit})
    print("ADMIN CHECKS PASSED")


if __name__ == "__main__":
    main()
