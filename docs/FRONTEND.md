# Бэкенд обращений: документация для фронтенда (v0.3)

Заменяет `api-contract-frontend-v0.2.md`. Описано только то, что реализовано и проверено сквозными тестами. Машиночитаемая версия: `docs/openapi.json`, Swagger у запущенного сервиса: `/docs`.

## 1. Быстрый старт

- Запуск: `docker compose up --build`, API на `http://localhost:8000`.
- Тестовые клиенты: `GET /v1/demo/clients` (в демо-режиме). Известные: `CLI-237683` (premium), `CLI-000001` (mass), `CLI-000002` (private).
- Токены для разработки: оператор `dev-operator`, старший оператор `dev-lead`, демо `dev-demo`. Админ создаётся бутстрап-токеном (раздел 8).
- Клиент идентифицируется заголовком `X-Client-Id`. В теле запроса `client_id` игнорируется.

## 2. Главный сценарий клиента

1. Клиент отправляет сообщение: `POST /v1/requests` с новым `Idempotency-Key`. Ответ `202` с `request_id` и `conversation_id`. Показать «Ищем ответ».
2. Подписаться на тред по WebSocket (раздел 5) или раз в 1,5 секунды опрашивать `GET /v1/requests/{request_id}`, не дольше 30 секунд.
3. Когда `status` стал `done`, смотреть `decision`:
   - `auto`: показать `reply.text` и кнопку «Помогло?» (раздел 4, оценка).
   - `clarify`: показать `reply.text` (это уточняющий вопрос). Ответ клиента отправлять в тот же тред (шаг 4).
   - `l2` или `escalated`: показать `reply.text` («Передали специалисту...»). Ответ специалиста придёт в тот же тред как сообщение с `author: "operator"`.
4. Продолжение разговора: `POST /v1/conversations/{conversation_id}/messages`. Возвращает `202`, дальше как с шага 2.
5. Если сервер ответил `409` с `details.reason: "conversation_closed"` (прошло больше 24 часов), начать новое обращение через `POST /v1/requests`.

Правило ключа идемпотентности: один `Idempotency-Key` на одно нажатие «Отправить». Повтор запроса при сетевой ошибке отправляйте с тем же ключом и тем же текстом, новое сообщение с новым ключом. Тот же ключ с другим текстом даёт `409` и `details.reason: "idempotency_mismatch"`.

## 3. Общие правила

- Базовый путь `/v1`, JSON в UTF-8, время ISO 8601 UTC.
- Ошибки всегда в одном формате, в том числе для несуществующих путей и внутренних сбоев:

```json
{ "error": { "code": "validation_error", "message": "Текст пустой", "details": { "field": "text" } } }
```

- Коды: `validation_error` 400, `unauthorized` 401, `forbidden` 403, `not_found` 404, `method_not_allowed` 405, `conflict` 409, `payload_too_large` 413, `internal_error` 500, `crm_unavailable` 503.
- Сбой агента или CRM не приводит к HTTP-ошибке. Это нормальное решение `escalated` с причиной в служебном поле. Клиенту показывается готовый `reply.text`.
- Текст ответов выводить только как текст, не как HTML.

Типы (TypeScript):

```ts
type Decision = "auto" | "clarify" | "l2" | "escalated";
type Status = "pending" | "processing" | "done" | "failed";
type Channel = "app_chat" | "web_chat" | "email" | "web_form" | "messenger";
type Priority = "low" | "normal" | "high" | "critical";
type TicketStatus = "open" | "awaiting_operator" | "awaiting_client" | "resolved";

interface Accepted { request_id: string; conversation_id: string; status: Status }

interface RequestStatus {
  request_id: string; conversation_id: string; status: Status;
  decision: Decision | null;
  classification: { category: string; subcategory: string; complexity: string; priority: Priority } | null;
  reply: { text: string; sources: string[] } | null;   // sources клиенту не показывать
  ticket_id: string | null;
  clarify_question: string | null;
  escalation_reason: string | null;                     // служебное, клиенту не показывать
}

interface Message { id: string; author: "client" | "agent" | "operator"; text: string; ticket_id: string | null; created_at: string }
```

## 4. Клиентские эндпоинты

- `POST /v1/requests`. Тело: `channel`, `text` (1–4000 символов, пробелы по краям обрезаются), необязательно `external_thread_id`, `channel_message_id`, `attachments_meta`. Ответ `202`.
- `POST /v1/conversations/{conversation_id}/messages`. Тело такое же. `404`, если тред чужой.
- `GET /v1/requests/{request_id}`: статус и решение (тип `RequestStatus`).
- `GET /v1/conversations/{conversation_id}`: `{ conversation_id, status, messages: Message[], tickets: [{ticket_id, status}] }`.
- `POST /v1/requests/{request_id}/feedback`. Тело `{ "helpful": true, "comment": null }` (комментарий до 500 символов). Ответ `201`.
- `GET /v1/demo/clients`: список тестовых клиентов, только в демо-режиме, иначе `404`.

Вложения: передаются только метаданные в `attachments_meta` (до 10 штук): `filename`, `mime_type`, `size_bytes`, `source` (`email_attachment`, `web_upload`, `messenger_media`), необязательно `checksum`. Сами файлы бэкенд не принимает, содержимое агенту не передаётся. Если текст непонятен без вложения, клиент получит уточняющий вопрос или передачу специалисту.

## 5. WebSocket

Адрес: `ws://<host>/v1/ws?client_id=<id>`. Браузер не умеет ставить заголовки, поэтому параметр. Без `client_id` соединение отклоняется (в проде личность задаёт шлюз).

Клиент отправляет:
- `{"type":"subscribe","conversation_id":"conv_..."}`. Сервер присылает `{"type":"snapshot", conversation_id, messages, requests}` с текущим состоянием, затем события. Подписка на чужой тред даёт `error` с `not_found`.
- `{"type":"ping"}`. Ответ `{"type":"pong"}`.

Сервер присылает:
- `message.created`: `conversation_id`, `message_id`, `request_id`, `author`. Текст сообщения берите из снимка или `GET /v1/conversations/{id}`.
- `request.updated`: `conversation_id`, `request_id`, `status`, `decision`, `result`. Поле `result` то же, что `reply`, `classification`, `ticket_id` и т.д. в статусе запроса, оно приходит всегда полным.
- `error` с `code`: `validation_error`, `not_found`, `unknown_type`, `payload_too_large` (сообщение больше 4096 символов), `too_many_subscriptions` (больше 20 тредов на соединение).

Правила: отбрасывайте дубли по `message_id`; при разрыве переподключайтесь и снова отправляйте `subscribe` (снимок восполнит пропущенное); медленный клиент, не принимающий данные 2 секунды, отключается сервером; опрос остаётся запасным путём.

## 6. Операторы L2

Заголовок `Authorization: Bearer <token>`. Права проверяет бэкенд, фронт только скрывает кнопки.

- `GET /v1/tickets?queue=l2&status=&priority=&limit=50` → `{ items }`, сортировка по приоритету, затем по времени. Поля: `ticket_id`, `conversation_id`, `request_id`, `priority`, `status`, `category`, `subcategory`, `reason`, `summary` (маскированное), `assignee`, `sla_due_at`, `sla_breached`, `created_at`.
- `GET /v1/tickets/{ticket_id}`: те же поля плюс `messages` (весь тред), `events` (история) и `agent_context`. Каждый элемент `agent_context` содержит `request_id`, `message_id` входящего сообщения, `entities` и `operator_draft` (`{text, sources, grounding}` или `null`). Сущности и черновики отображаются рядом с соответствующим сообщением. Отправка черновика требует явного ответа оператора.
- `POST /v1/tickets/{ticket_id}/reply`: `{ "text": "...", "close": false }`, ответ `202`. Сообщение попадает клиенту в тред. `close: true` закрывает тикет.
- `POST /v1/tickets/{ticket_id}/status`: `{ "status": "resolved" }`.
- `POST /v1/tickets/{ticket_id}/actions`: только старший оператор. `{ "action": "card_block", "params": {}, "confirmed": true }`. Действия: `refund`, `card_block`, `card_unblock`, `limit_change`, `product_change`, `personal_data_change`. Без `confirmed: true` будет `400`: показывайте второе подтверждение. Бэкенд ничего не исполняет, а фиксирует одобрение (`202`, `status: "recorded"`).

Что знать при построении экрана:
- В одном обращении не больше одного активного тикета. Когда клиент пишет повторно при открытом тикете, тот же тикет возвращается в `awaiting_operator`, а приоритет может вырасти. Второй тикет не появится.
- Тикет, не обработанный к `sla_due_at`, получает `sla_breached: true` и приоритет выше на уровень. Выделяйте такие тикеты. Тикеты в `awaiting_client` не просрочиваются.
- Параметры действий в журнале маскируются, не показывайте оператору номер карты из них.

## 7. Демо и защита

Роли `demo` и старший оператор:
- `GET /v1/requests/{request_id}/trace`: шаги `context`, `agent`, `policy` с задержкой, токенами, стоимостью, версиями и сработавшим правилом.
- `GET /v1/stats`: `total`, `decisions`, `containment`, `latency_ms_p50`, `latency_ms_p95`, `cost_usd_avg`, `cost_usd_total`, `by_category`.

## 8. Администрирование (роль `admin`)

- `POST /v1/admin/users`: `{ "user_id"?, "name", "role" }`, роли `operator_l2`, `operator_l2_lead`, `demo`, `admin`. Ответ `201` содержит `token`, он показывается один раз.
- `GET /v1/admin/users?role=&active=`, `GET /v1/admin/users/{user_id}`, `PATCH /v1/admin/users/{user_id}` (`name`, `role`, `is_active`), `POST /v1/admin/users/{user_id}/rotate-token`, `GET /v1/admin/audit?limit=`.
- Защиты: нельзя заблокировать себя (`400`), нельзя лишить доступа последнего админа (`409`, `details.reason: "last_admin"`), дубль `user_id` даёт `409`.
- Клиенты (демо): `GET/POST /v1/admin/clients`, `GET/PATCH/DELETE /v1/admin/clients/{client_id}`. `client_id` формата `CLI-<цифры>`, `client_segment`: `mass`, `mass_affluent`, `premium`, `private`, `sme`. Если выключено, `404`.
- Первого админа создаёт бутстрап-токен `ADMIN_BOOTSTRAP_TOKEN` из конфигурации, после этого токен убирают.

## 9. Пакетный прогон (для жюри, экран не обязателен)

Заголовок `X-Batch-Token`.
- `POST /v1/batch`: multipart, поле `file` (JSONL или CSV), `202` с `job_id`. Тот же файл повторно продолжает ту же задачу.
- `GET /v1/batch/{job_id}`: `status` (`running` или `done`), `total`, `done`, `failed`, `in_progress`.
- `GET /v1/batch/{job_id}/result`: JSONL по строке на каждый `request_id`. `409`, пока задача не завершена.

## 10. Чего фронт не делает

- Не показывает клиенту `escalation_reason`, `sources`, трейс.
- Не принимает решений за бэкенд (можно ли автоответ, в какую очередь).
- Не хранит состояние обращения у себя, источник правды бэкенд.
- Не отправляет `client_id` в теле запроса.
- Не вызывает агента: у фронта с ним нет контакта.

## 11. Известные ограничения

- Личность клиента и операторов задаётся заглушками (заголовок, токены), SSO нет.
- Ответы в реальные каналы не отправляются, статус доставки фиксируется в базе.
- Сообщения одного треда обрабатываются строго по очереди: два быстрых сообщения подряд получают ответы последовательно.
- Результаты по датасету кейса ещё не посчитаны.

## 12. Что изменилось с v0.2

- Единый формат ошибок теперь и для неизвестных путей (`404`, `405`) и внутренних сбоев (`500`).
- Повторный ключ идемпотентности с другим текстом даёт `409` (`idempotency_mismatch`).
- События WebSocket больше не обрываются на длинных ответах, `request.updated` всегда содержит полный `result`.
- Добавлены лимиты WebSocket: 4096 символов в сообщении, 20 подписок, отключение медленных клиентов.
- Повторные сообщения клиента не создают второй тикет в том же обращении.
- Метаданные вложений сохраняются и передаются агенту.
- Параметры действий оператора маскируются.
- Пустое имя пользователя после обрезки пробелов даёт `400`, а не `500`.
