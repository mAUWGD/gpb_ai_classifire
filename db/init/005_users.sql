-- Пользователи системы (операторы, демо, админы) и аудит админских действий.
-- Токены хранятся только в виде хеша, исходный токен показывается один раз при создании.
BEGIN;

CREATE TABLE users (
    user_id    text PRIMARY KEY CHECK (user_id ~ '^[A-Za-z0-9_.-]{3,40}$'),
    name       text NOT NULL CHECK (length(name) BETWEEN 1 AND 80),
    role       text NOT NULL CHECK (role IN ('operator_l2', 'operator_l2_lead', 'demo', 'admin')),
    token_hash text NOT NULL UNIQUE,
    is_active  boolean NOT NULL DEFAULT true,
    created_by text NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_users_role_active ON users (role) WHERE is_active;

-- Журнал админских действий. Удалений нет: пользователей блокируют, а не удаляют, чтобы сохранить историю.
CREATE TABLE admin_audit (
    id          bigserial PRIMARY KEY,
    actor       text NOT NULL,
    action      text NOT NULL,
    target_type text NOT NULL,
    target_id   text NOT NULL,
    payload     jsonb NOT NULL DEFAULT '{}'::jsonb,
    created_at  timestamptz NOT NULL DEFAULT now()
);
CREATE INDEX ix_audit_time ON admin_audit (created_at DESC);

COMMIT;
