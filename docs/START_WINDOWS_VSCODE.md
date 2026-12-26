# Запуск на Windows и в VS Code

Инструкция рассчитана на локальный запуск проекта из архива. Docker Compose запускает PostgreSQL, CRM-заглушку, маршрутизатор, агента, воркер, API и веб-интерфейс.

## 1. Подготовка

Установите [Docker Desktop](https://docs.docker.com/desktop/setup/install/windows-install/), [Python 3](https://www.python.org/downloads/windows/) и OpenSSL. Для работы из редактора установите [VS Code](https://code.visualstudio.com/). Docker Desktop должен работать в режиме Linux-контейнеров. Для первой сборки нужен доступ к интернету. Docker загружает базовые образы, зависимости и модель маршрутизации.

Распакуйте архив и откройте в PowerShell папку `gpb_ai_classifire`, в которой лежит `docker-compose.yml`. Проверьте инструменты и файлы:

```powershell
docker info
docker compose version
py -3 --version
openssl version
Get-Item .\docker-compose.yml
Get-ChildItem .\source -Filter *.docx
```

В `docker info` должна появиться секция **Server**. Используйте актуальный Docker Compose V2. Перед запуском положите предоставленные файлы DOCX в папку `source/`. Конвертировать их вручную не нужно. Если папка пуста, агент и маршрутизатор не запустятся. При замене документов перезапустите агент, маршрутизатор, API и воркер.

Если OpenSSL установлен вместе с Git for Windows, но его команда не найдена, проверьте типичный путь и добавьте его для текущего терминала:

```powershell
$gitOpenSsl = Join-Path $env:ProgramFiles 'Git\usr\bin'
if (Test-Path (Join-Path $gitOpenSsl 'openssl.exe')) {
    $env:Path = "$gitOpenSsl;$env:Path"
}
openssl version
```

Если файла там нет, укажите фактическую папку с `openssl.exe` или установите OpenSSL и откройте новый терминал.

## 2. Первый запуск

В корне проекта выполните:

```powershell
py -3 scripts/setup_local_auth.py
docker compose up -d --build --wait
docker compose -f demo-site/docker-compose.yml up -d --build --wait
docker compose ps
```

Первая команда создаёт пароль демопрофиля и самоподписанный TLS-сертификат для `localhost` и `127.0.0.1`. Для выбора пароля при первой настройке используйте `py -3 scripts/setup_local_auth.py --prompt` вместо первой команды. В обычном режиме пароль можно прочитать локально:

```powershell
Get-Content .\.local-auth\password
```

При первой сборке маршрутизатора скачиваются Python-зависимости, PyTorch и MiniLM. Дождитесь завершения команды. Повторные сборки используют кэш Docker, если он доступен. Для запуска стандартного демо ключ DeepSeek не нужен. Не публикуйте содержимое `.local-auth`, приватный ключ и файлы с секретами.

## 3. Проверка в браузере

| Куда зайти | Что использовать |
|---|---|
| [Клиентский чат](https://localhost:5173/) | ID `CLI-237683` и пароль из `.local-auth/password` или пароль, выбранный через `--prompt` |
| [Кабинет оператора](https://localhost:5174/operator) | Демо-токен `dev-operator` |
| [Swagger API](http://127.0.0.1:8000/docs) | Описание API. Операторские маршруты принимают Bearer-токен. |

При открытии `https://localhost:5173` браузер может предупредить о самоподписанном сертификате. Убедитесь, что адрес — именно `localhost:5173`, и используйте разрешённое браузером локальное исключение. Проверить HTTPS с явно указанным сертификатом можно из PowerShell:

```powershell
curl.exe --cacert .\.local-auth\tls\localhost.crt --head https://localhost:5173/
Invoke-RestMethod http://127.0.0.1:8000/ready
```

Проверка связки чата и оператора:

1. В клиентском интерфейсе откройте чат и отправьте «Как заказать выписку по счёту?».
2. В новом диалоге отправьте «С карты списали деньги, операцию не совершал».
3. В кабинете оператора обновите очередь и откройте созданный тикет. Отправьте ответ и проверьте, что он появился в клиентском чате.

## 4. Запуск в VS Code

1. Откройте папку `gpb_ai_classifire` через **File → Open Folder**. В проводнике должна быть видна `docker-compose.yml`.
2. Выберите **Terminal → New Terminal**. В списке профилей терминала выберите **PowerShell**, если открыт другой профиль.
3. В этом терминале выполните команды из раздела [«Первый запуск»](#2-первый-запуск). Docker Desktop должен оставаться запущенным. Браузер открывается на тех же адресах.
4. Для просмотра логов откройте второй терминал VS Code и выполните `docker compose logs -f api worker`. Нажатие **Ctrl+C** остановит просмотр логов. Контейнеры продолжат работать.

При запуске всего проекта через Docker локальное виртуальное окружение Python для контейнеров не требуется. Если используете `.venv` для запуска тестов или отладки локальных Python-файлов, выберите его через **Python: Select Interpreter** в палитре команд VS Code.

### Изменение фронтенда с обновлением страницы

Для этого режима нужен Node.js 22, как в Dockerfile фронтенда. Сертификат создайте по шагу 2. В первом терминале VS Code выполните:

```powershell
docker compose -f demo-site/docker-compose.yml stop
docker compose up -d --build --wait api worker
```

Во втором терминале из корня проекта запустите Vite:

```powershell
Set-Location .\demo-site
npm.cmd ci
npm.cmd run dev -- --host 127.0.0.1 --strictPort
```

Откройте `https://127.0.0.1:5173` или адрес, показанный Vite. Запросы `/v1/` Vite проксирует в API на `127.0.0.1:8000`. Для разработки кабинета оператора выполните `docker compose stop operator-ui` и запустите Vite из папки `operator-ui` на порту 5174. Чтобы вернуться к контейнерному запуску, остановите Vite через **Ctrl+C** и выполните из корня проекта команду запуска нужного интерфейса из раздела «Первый запуск».

### Только тесты бэкенда

Для таких тестов есть отдельный PostgreSQL и пошаговые команды в [инструкции к тестам](../tests/backend/README.md). Поднимать агент и маршрутизатор для этого набора не нужно.

## 5. Остановка и диагностика

```powershell
docker compose ps -a
docker compose logs --tail 80 api worker routing agent operator-ui
docker compose -f demo-site/docker-compose.yml logs --tail 80
docker compose stop
docker compose -f demo-site/docker-compose.yml stop
```

`docker compose stop` оставляет контейнеры и данные. Чтобы их возобновить, выполните `docker compose up -d --wait`. После изменений кода используйте `docker compose up -d --build --wait`.

| Симптом | Что проверить |
|---|---|
| Ошибка `dockerDesktopLinuxEngine` или `npipe` | Откройте Docker Desktop и дождитесь, пока `docker info` покажет **Server**. Если Docker Desktop завис, полностью закройте его, выполните `wsl --shutdown` и запустите снова. Эта команда завершит все работающие дистрибутивы WSL. |
| `bind source path does not exist` | Убедитесь, что вы в папке с `docker-compose.yml`, что папка `source/` содержит исходные файлы DOCX и что скрипт создал файлы в `.local-auth/tls`. |
| Порт 5173 или 8000 занят | Остановите предыдущий экземпляр проекта командой `docker compose stop` из его папки. Если на 5173 запущен Vite, остановите его в соответствующем терминале. |
| `no space left on device` | Проверьте свободное место на диске, где Docker Desktop хранит образы и данные. Для сборки модели потребуется свободное место сверх размера ZIP. |
| Сервис `routing` или `agent` не готов | Проверьте `docker compose logs --tail 80 routing agent`, наличие базы знаний и успешность скачивания модели при сборке. |
| Вход ещё не настроен | Проверьте, что существует `.local-auth/api.env`. После создания файла выполните `docker compose up -d --force-recreate api`. Если пароль задавали через `--prompt`, используйте его. |

Если после изменения базы знаний номера строк в ссылках перестали совпадать, перезапустите сервисы, чтобы они загрузили одну и ту же версию файла: `docker compose restart routing agent worker api`.
