# Тесты бэкенда

Набор проверяет HTTP и WebSocket, клиентские сессии, разграничение доступа, конкурентные запросы и ответы оператора, JSONL, аренду задачи воркером, повторную доставку и SLA. Контейнеры агента, классификатора, SafeGate и CRM не нужны. Ответ агента для отдельных проверок заменяется заданным в тесте решением. Вызовы CRM и вебхука подменяются тестами.

## Запуск на Windows

В PowerShell из корня проекта, при активной виртуальной среде:

```powershell
python -m pip install -r requirements.txt pytest
docker compose -f tests/backend/compose.yml up -d --wait
$env:TEST_API_DATABASE_URL = "postgresql+psycopg://backend_test:backend_test@127.0.0.1:55432/backend_test"
python -m pytest -q tests/backend
docker compose -f tests/backend/compose.yml down
```

Тестовая БД хранит данные в памяти. Тесты сами создают схему из `db/init` и удаляют её после каждой проверки. Можно указать другую тестовую БД PostgreSQL, если у пользователя есть право создавать и удалять собственные схемы. Без `TEST_API_DATABASE_URL` выполняются проверки без БД, остальные пропускаются.

Если порт 55432 занят, задай `$env:BACKEND_TEST_PORT = "55433"` перед запуском Compose и укажи тот же порт в строке подключения.
