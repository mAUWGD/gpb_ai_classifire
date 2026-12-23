> **Устарел.** Актуальная версия: `intake/docs/FRONTEND.md` (v0.3). Этот файл оставлен для истории.

# API бэкенда, контракт для фронтенда, v0.2

Заменяет v0.1. Описывает то, что реально реализовано и проверено сквозными тестами. Машиночитаемая версия: `intake/docs/openapi.json` (экспорт `python scripts/export_openapi.py`).

## Что изменилось по сравнению с v0.1

- Добавлен код ошибки `403 forbidden` (недостаточно прав).
- Обратная связь возвращает `201`, а не `202`.
- Реализованы все операторские эндпоинты, просмотр треда клиентом, трейс, статистика, список демо-клиентов.
- Добавлен WebSocket (раздел 4), опрос статуса остаётся запасным вариантом.
- Решение `escalated`: клиенту показывается только готовый текст из `reply.text`, а `escalation_reason` служебный и клиенту не показывается.

## 1. Общие правила

- Базовый путь `/v1`, JSON в UTF-8, время в ISO 8601 UTC.
- Клиент: заголовок `X-Client-Id` (задаёт шлюз-заглушка, в теле `client_id` игнорируется).
- Оператор: `Authorization: Bearer <token>`. Токены для разработки: `dev-operator` (роль `operator_l2`), `dev-lead` (`operator_l2_lead`), `dev-demo` (`demo`).
- Повторяемые `POST`: заголовок `Idempotency-Key` (до 64 символов), повтор вернёт тот же результат.
- Ошибки всегда в одном формате:

```json
{ "error": { "code": "validation_error", "message": "Текст пустой", "details": { "field": "text" } } }
```

Коды: `validation_error` 400, `unauthorized` 401, `forbidden` 403, `not_found` 404, `conflict` 409, `payload_too_large` 413.

- Ошибка агента или CRM не даёт HTTP-ошибку. Это нормальное решение `escalated` с причиной (например `agent_unavailable`), фронт показывает его как обычный результат.

## 2. Справочники

- `channel`: `app_chat`, `web_chat`, `email`, `web_form`, `messenger`.
- `status` обработки: `pending`, `processing`, `done`, `failed`.
- `decision`: `auto`, `clarify`, `l2`, `escalated`.
- `priority`: `low`, `normal`, `high`, `critical`.
- `author` сообщения: `client`, `agent`, `operator`.
- `ticket.status`: `open`, `awaiting_operator`, `awaiting_client`, `resolved`.
- Действия оператора: `refund`, `card_block`, `card_unblock`, `limit_change`, `product_change`, `personal_data_change`.

## 3. Клиентские эндпоинты

**Отправить обращение** `POST /v1/requests`. Тело: `channel`, `text` (1–4000), необязательные `external_thread_id`, `channel_message_id`, `attachments_meta`, `timestamp`. Ответ `202`: `request_id`, `conversation_id`, `status`.

**Продолжить тред** `POST /v1/conversations/{conversation_id}/messages`. Тело то же. `404`, если тред чужой, `409` с `details.reason: "conversation_closed"`, если с последнего сообщения прошло больше 24 часов (тогда создать новое обращение).

**Статус и решение** `GET /v1/requests/{request_id}`:

```json
{
  "request_id": "REQ_abc", "conversation_id": "conv_abc", "status": "done",
  "decision": "auto",
  "classification": { "category": "cards", "subcategory": "card_status", "complexity": "simple", "priority": "normal" },
  "reply": { "text": "...", "sources": ["cards_tariffs_v2.1"] },
  "ticket_id": null, "clarify_question": null, "escalation_reason": null
}
```

Что показывать по `decision`: `auto` текст ответа и кнопку «Помогло?»; `clarify` вопрос из `clarify_question`, клиент отвечает через «Продолжить тред»; `l2` и `escalated` текст из `reply.text` («Передали специалисту...»). Пока `status` равен `pending` или `processing`, поля решения пустые.

**Тред целиком** `GET /v1/conversations/{conversation_id}`: `status`, `messages` (`id`, `author`, `text`, `ticket_id`, `created_at`), `tickets` (`ticket_id`, `status`).

**Оценка ответа** `POST /v1/requests/{request_id}/feedback`, тело `{ "helpful": true, "comment": null }`, ответ `201`.

**Демо-клиенты** `GET /v1/demo/clients`: список тестовых `client_id`, доступен только когда бэкенд запущен в режиме демо (иначе `404`).

## 4. WebSocket

`ws://<host>/v1/ws?client_id=<id>` (браузер не умеет ставить заголовки, поэтому параметр; в проде личность задаёт шлюз). Без `client_id` соединение отклоняется.

Клиент отправляет:
- `{"type":"subscribe","conversation_id":"conv_..."}`: придёт `{"type":"snapshot", ...}` с текущим состоянием треда (сообщения и запросы), затем события.
- `{"type":"ping"}`: ответ `{"type":"pong"}`.

Сервер присылает:
- `message.created`: `conversation_id`, `message_id`, `request_id`, `author` (клиент, агент или оператор).
- `request.updated`: `conversation_id`, `request_id`, `status`, `decision`, `result` (то же, что в статусе запроса).
- `error`: `code` (`validation_error`, `not_found`, `unknown_type`).

Правила: дубли отбрасывать по `message_id`; при разрыве переподключиться и снова отправить `subscribe` (снимок восполнит пропущенное); опрос из раздела 3 остаётся запасным путём.

## 5. Операторские эндпоинты

Все с `Authorization: Bearer`. Права проверяет бэкенд, фронт только скрывает кнопки.

- `GET /v1/tickets?queue=l2&status=open&priority=high&limit=50` (роли оператор, старший): `{ "items": [...] }`, сортировка по приоритету, затем по времени. Поля тикета: `ticket_id`, `conversation_id`, `request_id`, `priority`, `status`, `category`, `subcategory`, `reason`, `summary` (маскированное), `assignee`, `sla_due_at`, `sla_breached`, `created_at`.
- `GET /v1/tickets/{ticket_id}`: те же поля плюс `messages` (весь тред) и `events` (история).
- `POST /v1/tickets/{ticket_id}/reply`, тело `{ "text": "...", "close": false }`, ответ `202` с `message_id`. Сообщение появляется в треде и приходит клиенту по WebSocket. `close: true` закрывает тикет.
- `POST /v1/tickets/{ticket_id}/actions`, тело `{ "action": "card_block", "params": {}, "confirmed": true }`. **Только старший оператор** (`403` для остальных). `confirmed` должен быть `true`, иначе `400`: фронт обязан показать второе подтверждение. Бэкенд не выполняет действие, а фиксирует одобрение; ответ `202 {"status":"recorded"}`.
- `POST /v1/tickets/{ticket_id}/status`, тело `{ "status": "resolved" }`, ответ `200`.
- Тикеты, которые не обработаны к `sla_due_at`, получают `sla_breached: true`, приоритет повышается на уровень. Тикеты в ожидании клиента не просрачиваются.

## 6. Демо и защита

Роли `demo` и старший оператор:
- `GET /v1/requests/{request_id}/trace`: шаги `context`, `agent`, `policy` с задержкой, токенами, стоимостью, версиями и сработавшим правилом. Остальным `403`.
- `GET /v1/stats`: `total`, `decisions`, `containment`, `latency_ms_p50/p95`, `cost_usd_avg`, `cost_usd_total`, `by_category` (количество, автоответы, задержка и стоимость по категории).

## 7. Пакетный прогон (для жюри, экран не обязателен)

Заголовок `X-Batch-Token`.
- `POST /v1/batch`: загрузка JSONL или CSV (multipart, поле `file`), ответ `202` с `job_id`. Повторная загрузка того же файла продолжает ту же задачу.
- `GET /v1/batch/{job_id}`: `status` (`running`, `done`), `total`, `done`, `failed`, `in_progress`.
- `GET /v1/batch/{job_id}/result`: JSONL, по строке на каждый `request_id` из файла. `409`, пока задача не завершена.

## 8. Чего фронт не делает

- Не выводит ответы как HTML, только как текст.
- Не показывает клиенту `escalation_reason`, `sources`, трейс.
- Не принимает решений за бэкенд (можно ли автоответ, какая очередь).
- Не хранит состояние обращения у себя, источник правды бэкенд.
- Не отправляет `client_id` в теле запроса.

## 9. Известные ограничения

- Личность клиента и оператора пока заглушки (заголовок, статичные токены), SSO нет.
- Ответы клиенту в реальные каналы не отправляются, статус доставки фиксируется в базе.
- Обращения одного треда обрабатываются строго по очереди, поэтому два быстрых сообщения подряд получают ответы последовательно.

## 10. Администрирование (роль `admin`)

Доступно только пользователям с ролью `admin`, остальным `403`. Первого админа создаёт бутстрап-токен из конфигурации (`ADMIN_BOOTSTRAP_TOKEN`), после этого его убирают.

**Пользователи системы** (операторы, демо, админы):
- `POST /v1/admin/users`: `{ "user_id": "ivan.p", "name": "Иван П.", "role": "operator_l2" }`, `user_id` можно не передавать, тогда сгенерируется. Роли: `operator_l2`, `operator_l2_lead`, `demo`, `admin`. Ответ `201` содержит `token`: **он показывается один раз**, в базе хранится только хеш.
- `GET /v1/admin/users?role=&active=`, `GET /v1/admin/users/{user_id}`: токены не возвращаются.
- `PATCH /v1/admin/users/{user_id}`: `name`, `role`, `is_active`. Пользователей блокируют, а не удаляют, чтобы сохранить историю.
- `POST /v1/admin/users/{user_id}/rotate-token`: выдаёт новый токен, старый перестаёт работать.
- `GET /v1/admin/audit?limit=50`: журнал админских действий (кто, что, над кем). Токены в журнал не попадают.

Защиты: нельзя менять собственную роль и блокировать себя (`400`); нельзя лишить доступа последнего активного админа (`409`, `details.reason: "last_admin"`); дубль `user_id` даёт `409`; `user_id` только `A-Za-z0-9_.-`, 3–40 символов.

**Клиенты банка** (только демо, если включено `CRM_ADMIN_ENABLED`, иначе `404`). Управляют тестовыми данными в заглушке CRM, а боевое чтение конвейера остаётся read-only:
- `GET /v1/admin/clients`, `GET /v1/admin/clients/{client_id}`
- `POST /v1/admin/clients`: `client_id` (формат `CLI-<цифры>`), `client_name`, `client_segment` (`mass`, `mass_affluent`, `premium`, `private`, `sme`), `tenure_months`, `active_products`. `201`, дубль `409`.
- `PATCH /v1/admin/clients/{client_id}`: любые из полей, кроме `client_id`.
- `DELETE /v1/admin/clients/{client_id}`.

Новые коды: `503 crm_unavailable`, если админ-интерфейс CRM недоступен.
