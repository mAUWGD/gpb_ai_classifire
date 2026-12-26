# Бэкенд обращений: документация для фронтенда (v0.3)

Заменяет `api-contract-frontend-v0.2.md`. Описано только то, что реализовано и проверено сквозными тестами. Машиночитаемая версия: `docs/openapi.json`, Swagger у запущенного сервиса: `/docs`.

## 1. Быстрый старт

- Запуск из корня: `python scripts/setup_local_auth.py`, затем `docker compose up -d --build` для бэкенда и кабинета оператора, `docker compose -f demo-site/docker-compose.yml up -d --build` для клиента. Клиентский сайт доступен через `https://localhost:5173`, Swagger API на `http://localhost:8000/docs`.
- Тестовые клиенты: `GET /v1/demo/clients` (в демо-режиме). Известные: `CLI-237683` (premium), `CLI-000001` (mass), `CLI-000002` (private).
- Токены для разработки: оператор `dev-operator`, старший оператор `dev-lead`, демо `dev-demo`. Админ создаётся бутстрап-токеном (раздел 8).
- Регистрация через `POST /v1/auth/register` с JSON `{"name":"Имя Фамилия","email":"client@example.test","password":"…"}`. Минимальная длина пароля — 12 символов. При успехе ответ `201` содержит `client_id`, `name`, `email`, `created_at`; повторный email даёт `409`.
- Вход через `POST /v1/auth/login` с JSON `{"client_id":"CLI-237683","password":"…"}`. Для зарегистрированного клиента в `client_id` передаётся email или выданный ID. При регистрации и входе API выдаёт cookie `support_session` с флагами `Secure`, `HttpOnly` и `SameSite=Strict`. Сессия живёт 8 часов.
- `GET /v1/auth/me` возвращает профиль текущей сессии (для демо-клиента — только `client_id`). `POST /v1/auth/logout` отзывает её на сервере.
- API берёт идентификатор клиента из сессии. Старый `X-Client-Id` доступен только при явном включении `DEMO_TRUST_CLIENT_HEADER=1` в демо-режиме и только для идентификаторов вне пространства `CLI-REG-`.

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
  reply: { text: string } | null;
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
- `GET /v1/conversations/{conversation_id}` возвращает переписку и тикеты. Сохраняйте `ETag` ответа и передавайте его в `If-None-Match` при опросе. Если состояние прежнее, API возвращает `304` без тела. Авторизация проверяется и для условного запроса.
- Сообщение автоответа содержит `request_id`, `sources_count` и последнюю оценку `feedback`. Ссылки для клиента имеют вид `GET /v1/requests/{request_id}/sources/{index}`, индекс начинается с нуля. Сервер выдаёт только фрагмент, указанный в этом автоответе, и проверяет версию базы знаний.
- `POST /v1/requests/{request_id}/feedback`. Тело `{ "helpful": true, "comment": null }` (комментарий до 500 символов). Ответ `201`. Повтор той же оценки не создаёт новое событие.
- `GET /v1/demo/clients`: список тестовых клиентов, только в демо-режиме, иначе `404`.

Вложения: передаются только метаданные в `attachments_meta` (до 10 штук): `filename`, `mime_type`, `size_bytes`, `source` (`email_attachment`, `web_upload`, `messenger_media`), необязательно `checksum`. Сами файлы бэкенд не принимает, содержимое агенту не передаётся. Если текст непонятен без вложения, клиент получит уточняющий вопрос или передачу специалисту.

## 5. WebSocket

Адрес `wss://localhost:5173/v1/ws`. Браузер отправляет сессионную cookie при подключении. Параметр `client_id` доступен только при включённом `DEMO_TRUST_CLIENT_HEADER` в демо-режиме.

Клиент отправляет:
- `{"type":"subscribe","conversation_id":"conv_..."}`. Сервер присылает `{"type":"snapshot", conversation_id, messages, requests}` с текущим состоянием, затем события. Подписка на чужой тред даёт `error` с `not_found`.
- `{"type":"ping"}`. Ответ `{"type":"pong"}`.

Сервер присылает:
- `message.created`: `conversation_id`, `message_id`, `request_id`, `author`. Текст сообщения берите из снимка или `GET /v1/conversations/{id}`.
- `request.updated`: `conversation_id`, `request_id`, `status`, `decision`, `result` с клиентскими полями статуса запроса. В `result.reply` приходит только текст.
- `error` с `code`: `validation_error`, `not_found`, `unknown_type`, `payload_too_large` (сообщение больше 4096 символов), `too_many_subscriptions` (больше 20 тредов на соединение).

Правила: отбрасывайте дубли по `message_id`; при разрыве переподключайтесь и снова отправляйте `subscribe` (снимок восполнит пропущенное); медленный клиент, не принимающий данные 2 секунды, отключается сервером; опрос остаётся запасным путём.

## 6. Операторы L2

Заголовок `Authorization: Bearer <token>`. Права проверяет бэкенд, фронт только скрывает кнопки.

В Swagger UI (`/docs`) нажмите **Authorize**, вставьте токен без префикса `Bearer` и подтвердите. Swagger добавит заголовок к защищённым операциям и в сгенерированный cURL.

- `GET /v1/tickets?queue=l2&status=&priority=&limit=50&offset=0` → `{ items, next_offset }`, сортировка по приоритету, затем по времени. Поля: `ticket_id`, `conversation_id`, `request_id`, `priority`, `status`, `category`, `subcategory`, `reason`, `summary` (маскированное), `assignee`, `sla_due_at`, `sla_breached`, `created_at`.
- `GET /v1/tickets/{ticket_id}`: те же поля плюс сложность исходного обращения, `messages`, `events` и `agent_context`. Чтобы читать переписку страницами, передайте `message_limit=50`. Следующую страницу более ранних сообщений запрашивайте с `before_message`, используя значение `previous_message` из ответа. Каждый элемент `agent_context` содержит `request_id`, `message_id` входящего сообщения, `entities` и `operator_draft` (`{text, sources, grounding}` или `null`). Сущности и черновики отображаются рядом с соответствующим сообщением. Отправка черновика требует явного ответа оператора.
- `POST /v1/tickets/{ticket_id}/reply`: `{ "text": "...", "close": false }`, ответ `202`. Сообщение попадает клиенту в тред. `close: true` закрывает тикет. При сетевом повторе используйте тот же `Idempotency-Key` до 64 символов. Ключ действует в пределах тикета и оператора. Повтор возвращает исходный ответ, включая случай, когда тикет уже закрыт. Новый ответ в закрытый тикет требует сначала сменить его статус.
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
- `POST /v1/batch`: multipart, поле `file` (JSONL или CSV), `202` с `job_id`. Загрузка сохраняет весь пакет одной транзакцией. Повтор того же файла возвращает прежнюю задачу и может восстановить недостающие строки старого частично загруженного пакета.
- `GET /v1/batch/{job_id}`: `status` (`running` или `done`), `total`, `done`, `failed`, `in_progress`.
- `GET /v1/batch/{job_id}/result`: JSONL по строке на каждый `request_id`. `409`, пока задача не завершена. `handoff_reason` включает причины передачи как в L2, так и на ручную проверку. Типовые телефоны, email и реквизиты маскируются в текстовых полях выгрузки. Для сопоставления с эталоном `request_id` переносится без изменений, поэтому не используйте персональные данные в идентификаторах.

## Интеграции каналов

Внешний адаптер сопоставляет отправителя с клиентом и передаёт запрос через `POST /v1/integrations/requests`, используя заголовок `X-Integration-Token`. Этот сервисный токен задаётся в `INTEGRATION_TOKEN`, разрешает работу с клиентскими идентификаторами и хранится только на сервере адаптера.

Тело совпадает с `POST /v1/requests` и дополнительно требует `client_id`. Используйте `external_thread_id` для связи переписки и `channel_message_id` для защиты от повторной доставки. Результат читается через `GET /v1/integrations/clients/{client_id}/requests/{request_id}`. Диалог и ответы оператора доступны через `GET /v1/integrations/clients/{client_id}/conversations/{conversation_id}` с тем же токеном.

`DELIVERY_WEBHOOK_URL` задаёт URL адаптера, `DELIVERY_WEBHOOK_TOKEN` его необязательный Bearer-токен, `DELIVERY_WEBHOOK_CHANNELS` список каналов через запятую. Воркер отправляет JSON с полями `channel`, `client_id`, `conversation_id`, `external_thread_id`, `message_id`, `author` и `text`. Заголовок `Idempotency-Key` остаётся неизменным при повторах. Адаптер должен дедуплицировать по этому ключу и возвращать 2xx после приёма. Шлюзы почты и мессенджеров настраиваются отдельно.

## 10. Клиентский интерфейс

- Не принимает решений за бэкенд (можно ли автоответ, в какую очередь).
- Не хранит состояние обращения у себя, источник правды бэкенд.
- Отправляет `client_id` в теле только при входе.
- Не вызывает агента: у фронта с ним нет контакта.

## 11. Известные ограничения

- Для входа настроен один демопрофиль клиента. Операторский API использует Bearer-токены. SSO отсутствует.
- Без настроенного вебхука доставка симулируется, а в аудите ставится `simulated: true`. Вебхук принимает ответы агента и оператора для настроенных каналов.
- Сообщения одного треда обрабатываются строго по очереди: два быстрых сообщения подряд получают ответы последовательно.
- Результаты по датасету кейса ещё не посчитаны.

## 12. Что изменилось с v0.2

- Единый формат ошибок теперь и для неизвестных путей (`404`, `405`) и внутренних сбоев (`500`).
- Повторный ключ идемпотентности с другим текстом даёт `409` (`idempotency_mismatch`).
- `request.updated` содержит клиентский результат обработки, включая текст ответа.
- Добавлены лимиты WebSocket: 4096 символов в сообщении, 20 подписок, отключение медленных клиентов.
- Повторные сообщения клиента не создают второй тикет в том же обращении.
- Метаданные вложений сохраняются и передаются агенту.
- Параметры действий оператора маскируются.
- Пустое имя пользователя после обрезки пробелов даёт `400`, а не `500`.
