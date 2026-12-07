# Lending Service

## Локальный запуск в Docker Desktop

Открой PowerShell в корне репозитория и выполни команды.

```powershell
Set-Location .\lending-service
docker build --tag lending-service:local .
docker run --rm --detach --name lending-local --publish 127.0.0.1:18000:8000 lending-service:local
```

Контейнер слушает порт `8000`. Для локальной проверки Docker открывает порт `18000` на адресе `127.0.0.1`. `SERVICE_NAME` и `LOG_LEVEL` можно передать через `--env` при старте. По умолчанию используются `lending-service` и `INFO`.

```powershell
Invoke-RestMethod http://127.0.0.1:18000/health/live
docker inspect --format '{{.State.Health.Status}}' lending-local
docker logs lending-local
```

Запрос возвращает `{"status":"ok"}`. Docker меняет `starting` на `healthy` после первой успешной проверки. Swagger можно открыть по адресу `http://127.0.0.1:18000/lending/docs`.

## Метрики

После запроса к `/health/live` проверь вывод Prometheus.

```powershell
curl.exe -s http://127.0.0.1:18000/metrics
```

`lending_http_requests_total` показывает количество запросов по методу, шаблону маршрута и статусу. `lending_http_request_duration_seconds` показывает распределение времени обработки. В Linux-контейнере также доступны `process_cpu_seconds_total` и `process_resident_memory_bytes`. На командном стенде `/metrics` предназначен для прямого опроса по приватной сети.

После проверки останови контейнер командой `docker stop lending-local`. Флаг `--rm` удалит остановленный контейнер. Образ `lending-service:local` можно использовать для повторного запуска.

## Запуск с PostgreSQL 16 и миграцией

Для демонстрации открой PowerShell в папке `lending-service`. Команды ниже поднимают временную БД в отдельной сети Docker. API будет доступен на `127.0.0.1:18001`, чтобы его можно было запустить рядом с примером на порту 18000. PostgreSQL доступен только из контейнеров этой сети. При остановке контейнера БД демонстрационные данные удалятся.

**1. Собери образ и запусти PostgreSQL.** Пароли генерируются для этого запуска. У PostgreSQL и приложения разные учётные записи.

```powershell
docker build -t lending-service:local .
$bootstrapPassword = [guid]::NewGuid().ToString('N')
$lendingPassword = [guid]::NewGuid().ToString('N')
docker network create lending-demo
docker run --rm -d --name lending-demo-db --network lending-demo -e "POSTGRES_PASSWORD=$bootstrapPassword" postgres:16.16-bookworm
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    docker exec lending-demo-db pg_isready -q -h 127.0.0.1 -U postgres -d postgres
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 1
}
if ($LASTEXITCODE -ne 0) { throw 'PostgreSQL ещё не запустился' }
@"
CREATE ROLE lending_local LOGIN PASSWORD '$lendingPassword';
CREATE DATABASE lending_db OWNER lending_local;
REVOKE CONNECT ON DATABASE lending_db FROM PUBLIC;
"@ | docker exec -i lending-demo-db psql -X -U postgres -d postgres -v ON_ERROR_STOP=1
if ($LASTEXITCODE -ne 0) { throw 'Ошибка создания базы Lending' }
```

**2. Запусти API и примени миграцию.** В том же окне PowerShell передай сервису адрес его базы. Если используешь собственный пароль со специальными символами, закодируй его через `[uri]::EscapeDataString($lendingPassword)` перед подстановкой в URL.

```powershell
$env:LENDING_DATABASE_URL = "postgresql://lending_local:${lendingPassword}@lending-demo-db:5432/lending_db"
docker run --rm -d --name lending-demo-api --network lending-demo -p 127.0.0.1:18001:8000 -e LENDING_DATABASE_URL lending-service:local
curl.exe -i --retry 10 --retry-connrefused http://127.0.0.1:18001/health/live
curl.exe -i http://127.0.0.1:18001/health/ready
docker exec lending-demo-api alembic upgrade head
docker exec lending-demo-api alembic current
docker exec lending-demo-api alembic check
curl.exe -i http://127.0.0.1:18001/health/ready
```

На пустой базе ожидай `live → 200` и `ready → 503`. После `upgrade head` команда `current` покажет `0001_initial (head)`, а `ready` вернёт `200` и `{"status":"ok"}`. Команда `check` сравнивает схему с моделями SQLAlchemy. В командном окружении миграцию запускают один раз перед вводом реплик в работу.

**3. Выполни автотесты и заверши демонстрацию.** Тестовый контейнер использует подготовленную временную БД и код из текущей папки.

```powershell
$serviceDir = (Get-Location).Path
docker run --rm --network lending-demo -e LENDING_DATABASE_URL -e HOME=/tmp --mount "type=bind,source=$serviceDir,target=/app,readonly" lending-service:local sh -ec 'python -m pip install --user --no-cache-dir -r requirements-dev.txt && python -m pytest -p no:cacheprovider -q'
docker stop lending-demo-api lending-demo-db
docker network rm lending-demo
Remove-Item Env:LENDING_DATABASE_URL
```

Назначение таблиц, примеры ограничений и результаты проверок описаны в [заметках к защите](DEFENSE_NOTES.md#пункт-2-база-данных).

## Авторизация и внутренний Gateway

Для защищённых операций Lending получает следующие переменные в окружении контейнера. Секреты должны совпадать с настройками Users и внутреннего Gateway.

| Переменная | Значение |
|---|---|
| `JWT_SECRET` | Случайный общий секрет с Users длиной от 32 байт. |
| `JWT_ALGORITHM` | `HS256`. |
| `INTERNAL_GATEWAY_URL` | HTTPS-адрес внутреннего Gateway, например `https://gateway:8443` при соответствующей настройке DNS и сертификата. |
| `INTERNAL_API_KEY` | Общий ключ для заголовка `X-Internal-Key` внутренних запросов. |
| `TLS_CA_FILE` | Путь внутри контейнера к доверенному сертификату CA в PEM. Файл монтируется для чтения. |

`require_roles()` из `app/auth.py` подключается к защищённым обработчикам FastAPI через `Depends`. Обработчик получает `Actor` с ID из проверенного JWT. Запросы к Users и Catalog выполняются через `GatewayDependency` из `app/internal.py`. Для новых операций с книгой используется `require_active_book()`, для выдачи дополнительно `require_active_reader()`. Доступ к уже сохранённой истории допускает архивное издание.

Автотесты пункта 3 создают тестовые обработчики и имитируют ответы Users и Catalog в процессе pytest. Из папки `lending-service` выполни команды.

```powershell
docker build -t lending-service:local .
$serviceDir = (Get-Location).Path
docker run --rm -e HOME=/tmp --mount "type=bind,source=$serviceDir,target=/app,readonly" lending-service:local sh -ec 'python -m pip install --user --no-cache-dir -r requirements-dev.txt && python -m pytest -p no:cacheprovider -q tests/test_access.py'
```

## Бизнес-маршруты Lending

Маршруты и параметры собраны в Swagger по `/lending/docs`. Для вызовов на командном стенде нужны применённая миграция, настройки внутреннего Gateway и Bearer-токен подходящей роли, выданный Users. Для каждого нового POST или PATCH передавай новый UUID в `Idempotency-Key`. При повторе операции используй прежний UUID и те же параметры. В PATCH для ремонта повреждённого экземпляра передай `status: "available"` и новое состояние, например `condition: "fair"`.

Для локальной проверки API выполни команды раздела «Запуск с PostgreSQL 16 и миграцией». Чтобы запустить только сценарии пункта 4, замени команду pytest в тестовом контейнере на `python -m pytest -p no:cacheprovider -m postgres -q tests/test_lending_api.py`. Тесты применяют миграцию в отдельной временной схеме для каждого сценария, используют реальные транзакции PostgreSQL и подставляют ответы Users и Catalog.

## Outbox Publisher

Запусти Publisher отдельным контейнером из образа Lending с командой `python -m app.publisher`. Контейнеру нужны `LENDING_DATABASE_URL` к основной БД с применёнными миграциями и `RABBITMQ_URL` с учётными данными. Оба адреса передаются из окружения. Publisher объявляет durable topic exchange `library.events`. Для доставки Catalog или настройки стенда должны создать durable очередь `catalog.availability` и привязать её к exchange по ключу `#`. Пока привязки нет, событие остаётся в Outbox и Publisher повторяет попытки.

```powershell
docker run --rm --detach --name outbox-publisher --network lending-demo -e LENDING_DATABASE_URL -e RABBITMQ_URL lending-service:local python -m app.publisher
docker logs outbox-publisher
```

Для примера в PowerShell сеть `lending-demo`, образ и переменная БД берутся из раздела локального запуска с PostgreSQL. В `RABBITMQ_URL` передай адрес брокера, доступного в этой сети. Скрейп Prometheus идёт напрямую на `outbox-publisher:8000/metrics` по закрытой сети. `lending_outbox_pending` и `lending_outbox_oldest_pending_seconds` описывают общую очередь в БД. При нескольких репликах их следует агрегировать через `max`. Для ошибок и подтверждений используются `lending_outbox_publish_attempts_total` и `lending_outbox_db_errors_total`. `lending_outbox_db_snapshot_ok` показывает, успешно ли завершился последний опрос БД.

### Проверка Publisher на временном RabbitMQ

В папке `lending-service` с подготовленной демонстрационной PostgreSQL из предыдущего раздела запусти отдельный RabbitMQ. Переменная `TEST_RABBITMQ_URL` предназначена для изолированного тестового брокера или vhost: тесты публикуют сообщения и меняют привязки тестовых очередей.

```powershell
docker build -t lending-service:local .
$rabbitTestPassword = [guid]::NewGuid().ToString('N')
docker run --rm --detach --name lending-demo-rabbit --network lending-demo -e RABBITMQ_DEFAULT_USER=lending_demo -e "RABBITMQ_DEFAULT_PASS=$rabbitTestPassword" rabbitmq:4.4.1
for ($attempt = 0; $attempt -lt 30; $attempt++) {
    docker exec --user rabbitmq lending-demo-rabbit rabbitmq-diagnostics -q check_running 2>$null
    if ($LASTEXITCODE -eq 0) { break }
    Start-Sleep -Seconds 1
}
if ($LASTEXITCODE -ne 0) { throw 'RabbitMQ ещё не запустился' }
$env:TEST_RABBITMQ_URL = "amqp://lending_demo:${rabbitTestPassword}@lending-demo-rabbit:5672/"
$serviceDir = (Get-Location).Path
docker run --rm --network lending-demo -e LENDING_DATABASE_URL -e TEST_RABBITMQ_URL -e HOME=/tmp --mount "type=bind,source=$serviceDir,target=/app,readonly" lending-service:local sh -ec 'python -m pip install --user --no-cache-dir -r requirements-dev.txt && python -m pytest -p no:cacheprovider -m rabbitmq -q'
docker stop lending-demo-rabbit
Remove-Item Env:TEST_RABBITMQ_URL
```

## Фоновая обработка броней и просрочек

`python -m app.maintenance` запускает отдельный процесс из образа Lending. Он закрывает истёкшие готовые брони, передаёт освободившиеся экземпляры по FIFO и фиксирует просроченные выдачи. Процессу нужен `LENDING_DATABASE_URL` к основной PostgreSQL с применённой миграцией.

В PowerShell из папки `lending-service` после запуска демонстрационной БД выполни команды.

```powershell
docker build -t lending-service:local .
docker run --rm --detach --name lending-maintenance --network lending-demo -e LENDING_DATABASE_URL lending-service:local python -m app.maintenance
docker logs lending-maintenance
```

На стенде Prometheus опрашивает `lending-maintenance:8000/metrics` в закрытой сети. Счётчик `lending_maintenance_changes_total` по метке `operation` показывает истёкшие брони, новые назначения и просрочки. `lending_maintenance_db_errors_total` считает неудачные транзакции фонового процесса.

Чтобы проверить логику на временной PostgreSQL, выполни команды раздела «Запуск с PostgreSQL 16 и миграцией». В тестовом контейнере запусти `python -m pytest -p no:cacheprovider -q tests/test_maintenance.py`. По завершении останови `lending-maintenance` командой `docker stop lending-maintenance`.

## Интерфейс Lending

Точка входа — `https://localhost:8080/lending/index.html`. Войди через общий раздел Users. Читатель видит свои брони, открытые выдачи, историю и нарушения. Библиотекарь и администратор видят кабинет сотрудника. В нём можно работать с экземплярами, оформлять выдачу из готовой брони, принимать возврат и смотреть сводку читателя.

При сборке командного стенда раздавай `frontend/` как корень статики. Страница подключает `/assets/style.css` и `/assets/common.js` из ветки Users. Gateway должен отдавать `/lending/index.html`, `/lending/lending.css`, `/lending/lending.js` и `/lending/views.js` как статические файлы. Пути API из `docs/API.md` идут в Lending Service. В проверенной ветке DevOps `/lending/` целиком направлен в API, поэтому правила раздачи этих файлов нужно согласовать при интеграции.

На стенде сотрудник добавляет экземпляр, читатель бронирует издание, сотрудник открывает готовую бронь и нажимает «Выдать». После возврата читатель видит запись в истории. Если экземпляр вернулся в пригодном состоянии и есть ожидающая бронь, следующий читатель видит статус «Готова к получению». После сетевой ошибки повтори действие в том же диалоге с теми же данными. Интерфейс передаст исходный `Idempotency-Key`.
