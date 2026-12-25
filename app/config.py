import json
import os

DATABASE_URL = os.getenv("DATABASE_URL", "postgresql+psycopg://bank:bank@localhost:5432/agent")
CONVERSATION_WINDOW_HOURS = int(os.getenv("CONVERSATION_WINDOW_HOURS", "24"))

CRM_URL = os.getenv("CRM_URL", "http://localhost:8001")
CRM_TIMEOUT_S = float(os.getenv("CRM_TIMEOUT_S", "0.3"))

AGENT_URL = os.getenv("AGENT_URL", "http://localhost:8002")
AGENT_TIMEOUT_S = float(os.getenv("AGENT_TIMEOUT_S", "38"))
WORKER_LEASE_S = float(os.getenv("WORKER_LEASE_S", "60"))
WORKER_POLL_S = float(os.getenv("WORKER_POLL_S", "0.5"))
MAX_ATTEMPTS = int(os.getenv("MAX_ATTEMPTS", "3"))

DEMO_MODE = os.getenv("DEMO_MODE", "0") == "1"
BATCH_TOKEN = os.getenv("BATCH_TOKEN") or ("dev-batch-token" if DEMO_MODE else "")
BATCH_MAX_ROWS = int(os.getenv("BATCH_MAX_ROWS", "5000"))
BATCH_MAX_BYTES = int(os.getenv("BATCH_MAX_BYTES", str(10 * 1024 * 1024)))

# Токены операторов для MVP. Роли: operator_l2, operator_l2_lead (подтверждает действия), demo (трейс).
_DEFAULT_OPERATORS = {
    "dev-operator": {"name": "operator1", "role": "operator_l2"},
    "dev-lead": {"name": "lead1", "role": "operator_l2_lead"},
    "dev-demo": {"name": "demo", "role": "demo"},
}
OPERATOR_TOKENS = os.getenv("OPERATOR_TOKENS") or json.dumps(_DEFAULT_OPERATORS if DEMO_MODE else {})

SLA_SWEEP_S = float(os.getenv("SLA_SWEEP_S", "30"))
DELIVERY_POLL_S = float(os.getenv("DELIVERY_POLL_S", "0.5"))
KNOWLEDGE_BASE_PATH = os.getenv("KNOWLEDGE_BASE_PATH", "source/knowledge_base.md")
DEMO_CLIENTS = [c for c in os.getenv("DEMO_CLIENTS", "CLI-237683,CLI-000001,CLI-000002").split(",") if c]

# Администрирование. Бутстрап-токен нужен только для создания первого админа, потом его убирают.
ADMIN_BOOTSTRAP_TOKEN = os.getenv("ADMIN_BOOTSTRAP_TOKEN", "")
# Правка клиентов идёт через админ-эндпоинты заглушки CRM и только в демо. Чтение для конвейера остаётся read-only.
CRM_ADMIN_ENABLED = os.getenv("CRM_ADMIN_ENABLED", "0") == "1"
CRM_ADMIN_URL = os.getenv("CRM_ADMIN_URL", CRM_URL)
CRM_ADMIN_TOKEN = os.getenv("CRM_ADMIN_TOKEN", "dev-crm-admin")

CLIENT_PASSWORD_HASH = os.getenv("CLIENT_PASSWORD_HASH", "")
CLIENT_SESSION_SECURE = os.getenv("CLIENT_SESSION_SECURE", "1") == "1"
DEMO_TRUST_CLIENT_HEADER = os.getenv("DEMO_TRUST_CLIENT_HEADER", "0") == "1"

INTEGRATION_TOKEN = os.getenv("INTEGRATION_TOKEN", "")
DELIVERY_WEBHOOK_URL = os.getenv("DELIVERY_WEBHOOK_URL", "")
DELIVERY_WEBHOOK_TOKEN = os.getenv("DELIVERY_WEBHOOK_TOKEN", "")
DELIVERY_WEBHOOK_CHANNELS = frozenset(
    channel.strip() for channel in os.getenv("DELIVERY_WEBHOOK_CHANNELS", "email,messenger,web_form,app_chat").split(",")
    if channel.strip()
)
