# Кабинет оператора

Интерфейс тикетов входит в основной Compose-проект. Запуск из корня репозитория вместе с бэкендом:

```powershell
docker compose up -d --build --wait
```

Адрес по умолчанию — https://localhost:5174/operator. API подключается через `OPERATOR_BACKEND_URL` (по умолчанию `http://api:8000` в сети основного проекта). Ссылка на демосайт задаётся через `DEMO_SITE_URL`. Локально используется сертификат из `.local-auth/tls` в корне репозитория.

Перезапуск только операторского интерфейса из корня — `docker compose up -d --no-deps --build operator-ui`.
