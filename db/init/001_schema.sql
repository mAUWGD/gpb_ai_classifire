-- Схема приёма и обработки обращений, PostgreSQL 16.
-- Источник правды для схемы. Применяется при первом старте контейнера db.
-- Дальнейшие изменения: 002_*.sql, 003_*.sql (без правки 001 после релиза).

BEGIN;

-- Тред клиента. Статус обращения отдельно от статуса тикета.
CREATE TABLE conversations (
    id                      text PRIMARY KEY,
    client_id               text NOT NULL,
    channel                 text NOT NULL CHECK (channel IN ('app_chat', 'web_chat', 'email', 'web_form', 'messenger')),
    external_thread_id      text,
    status                  text NOT NULL DEFAULT 'open'
                            CHECK (status IN ('open', 'awaiting_operator', 'awaiting_client', 'resolved')),
    related_conversation_id text REFERENCES conversations (id),
    created_at              timestamptz NOT NULL DEFAULT now(),
    last_message_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_conv_thread UNIQUE (client_id, channel, external_thread_id)
);
CREATE INDEX ix_conv_client ON conversations (client_id);

-- Сообщения треда. Сырой текст хранится с ограниченным доступом.
-- В трейсах и логах попадает только маскированный текст.
CREATE TABLE messages (
    id              text PRIMARY KEY,
    conversation_id text NOT NULL REFERENCES conversations (id),
    author          text NOT NULL CHECK (author IN ('client', 'agent', 'operator')),
    text            text NOT NULL,
    ticket_id       text,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_msg_conv_time ON messages (conversation_id, created_at);

-- Одно входящее сообщение клиента как единица обработки.
-- Воркер берёт строки status = 'pending' через SKIP LOCKED и ставит lease_until.
CREATE TABLE requests (
    request_id         text PRIMARY KEY,
    client_id          text NOT NULL,
    conversation_id    text NOT NULL REFERENCES conversations (id),
    message_id         text NOT NULL UNIQUE REFERENCES messages (id),
    channel            text NOT NULL CHECK (channel IN ('app_chat', 'web_chat', 'email', 'web_form', 'messenger')),
    channel_message_id text,
    idempotency_key    text,
    status             text NOT NULL DEFAULT 'pending'
                       CHECK (status IN ('pending', 'processing', 'done', 'failed')),
    decision           text CHECK (decision IN ('auto', 'clarify', 'l2', 'escalated')),
    result             jsonb,
    attempts           integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    lease_until        timestamptz,
    created_at         timestamptz NOT NULL DEFAULT now(),
    updated_at         timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_req_idem UNIQUE (client_id, idempotency_key),
    CONSTRAINT uq_req_channel_msg UNIQUE (client_id, channel, channel_message_id),
    CONSTRAINT ck_req_done_has_decision CHECK (status <> 'done' OR decision IS NOT NULL)
);
CREATE INDEX ix_req_queue ON requests (created_at) WHERE status = 'pending';
CREATE INDEX ix_req_lease ON requests (lease_until) WHERE status = 'processing';
CREATE INDEX ix_req_conv ON requests (conversation_id, created_at);

-- Тикет для оператора. Создаётся по решению l2 или escalated.
-- Идемпотентность: ключ 'ticket:' || request_id, повтор не создаёт дубль.
CREATE TABLE tickets (
    id              text PRIMARY KEY,
    conversation_id text NOT NULL REFERENCES conversations (id),
    request_id      text NOT NULL REFERENCES requests (request_id),
    idempotency_key text NOT NULL UNIQUE,
    queue           text NOT NULL DEFAULT 'l2',
    priority        text NOT NULL CHECK (priority IN ('low', 'normal', 'high', 'critical')),
    status          text NOT NULL DEFAULT 'open'
                    CHECK (status IN ('open', 'awaiting_operator', 'awaiting_client', 'resolved')),
    category        text,
    subcategory     text,
    reason          text,
    summary         text,
    assignee        text,
    sla_due_at      timestamptz,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_tickets_queue ON tickets (queue, status, priority, created_at);
CREATE INDEX ix_tickets_conv ON tickets (conversation_id);

ALTER TABLE messages
    ADD CONSTRAINT fk_msg_ticket FOREIGN KEY (ticket_id) REFERENCES tickets (id);

-- Журнал событий для истории обращения и аудита.
CREATE TABLE events (
    id              bigserial PRIMARY KEY,
    conversation_id text REFERENCES conversations (id),
    request_id      text REFERENCES requests (request_id),
    ticket_id       text REFERENCES tickets (id),
    type            text NOT NULL CHECK (type IN (
                        'message_received', 'agent_called', 'auto_resolved', 'clarify_sent',
                        'routed_l2', 'escalated', 'blocked', 'operator_reply',
                        'operator_action', 'status_changed', 'delivered', 'delivery_failed')),
    payload         jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at      timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_events_conv ON events (conversation_id, created_at);
CREATE INDEX ix_events_ticket ON events (ticket_id);

-- Трейс шагов. Только маскированные данные, версии для воспроизводимости.
CREATE TABLE traces (
    id            bigserial PRIMARY KEY,
    request_id    text NOT NULL REFERENCES requests (request_id),
    step          text NOT NULL CHECK (step IN ('intake', 'context', 'agent', 'policy', 'execute')),
    tool          text,
    input_masked  jsonb,
    output_masked jsonb,
    latency_ms    integer CHECK (latency_ms >= 0),
    tokens_in     integer CHECK (tokens_in >= 0),
    tokens_out    integer CHECK (tokens_out >= 0),
    cost_usd      numeric(10, 6) CHECK (cost_usd >= 0),
    decision      text,
    versions      jsonb NOT NULL DEFAULT '{}'::jsonb,
    error         text,
    created_at    timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_traces_req ON traces (request_id, id);

-- Статус отправки ответа клиенту в канал. Повтор с тем же ключом не дублирует отправку.
CREATE TABLE deliveries (
    id              bigserial PRIMARY KEY,
    message_id      text NOT NULL UNIQUE REFERENCES messages (id),
    channel         text NOT NULL,
    idempotency_key text NOT NULL UNIQUE,
    status          text NOT NULL DEFAULT 'pending' CHECK (status IN ('pending', 'sent', 'failed')),
    attempts        integer NOT NULL DEFAULT 0 CHECK (attempts >= 0),
    last_error      text,
    created_at      timestamptz NOT NULL DEFAULT now(),
    updated_at      timestamptz NOT NULL DEFAULT now()
);

-- Версии конфигурации политики: пороги, allow-list, таксономия, промпт.
-- Одна активная версия на вид.
CREATE TABLE config_versions (
    id         text PRIMARY KEY,
    kind       text NOT NULL CHECK (kind IN ('thresholds', 'allow_list', 'taxonomy', 'prompt')),
    version    text NOT NULL,
    body       jsonb NOT NULL,
    is_active  boolean NOT NULL DEFAULT false,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT uq_cfg_version UNIQUE (kind, version)
);
CREATE UNIQUE INDEX uq_cfg_active ON config_versions (kind) WHERE is_active;

COMMIT;
