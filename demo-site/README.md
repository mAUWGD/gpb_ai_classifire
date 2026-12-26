# Сайт-Демо

Клиентский интерфейс — самостоятельный Compose-проект. Запуск из этой папки:

```powershell
docker compose up -d --build --wait
```

Адрес по умолчанию — https://localhost:5173/. API подключается через `DEMO_BACKEND_URL` (в Docker Desktop по умолчанию `http://host.docker.internal:8000`). Для отдельного развёртывания задайте `DEMO_TLS_DIR` с файлами сертификата `localhost.crt` и ключа `localhost.key`, при необходимости `DEMO_SITE_PORT` и `OPERATOR_UI_URL`. Локально используется сертификат из `../.local-auth/tls`.

Контейнер запускается независимо; для входа и переписки нужен доступный API. Остановка — `docker compose stop`.
