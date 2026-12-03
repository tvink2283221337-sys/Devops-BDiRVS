# Catalog Service

Catalog хранит издания, авторов, жанры и сохранённый снимок наличия в собственной PostgreSQL `catalog_db`. API и consumer запускаются из одного Docker-образа. Описание полей, маршрутов и событий приведено в командных контрактах. [Индивидуальное задание](../docs/TASK_CATALOG.md), [Техническое задание](../docs/TECHNICAL_SPEC.md), [Схема БД](../docs/DATABASE.md#catalog_db-серафим), [API](../docs/API.md#catalog-service)

## Локальный запуск в Docker Desktop

Выполните из корня репозитория в PowerShell. Файл `catalog-service/tests/.env.catalog-tests` создаётся с локальными случайными значениями и игнорируется Git. Тестовый Compose создаёт отдельный проект `bdirvs-catalog` с приватной сетью и собственными данными.

```powershell
& .\catalog-service\tests\init-env.ps1
$catalogCompose = @(
  'compose', '--env-file', 'catalog-service/tests/.env.catalog-tests',
  '-f', 'catalog-service/tests/compose.yml', '-p', 'bdirvs-catalog'
)
docker @catalogCompose up --build --wait catalog consumer
docker @catalogCompose run --build --rm tests
docker @catalogCompose run --build --rm ui
docker @catalogCompose run --rm migrate alembic check
docker @catalogCompose ps
```

Сервис `migrate` однократно применяет `alembic upgrade head` перед запуском API. PostgreSQL primary и standby связаны потоковой репликацией. Порты API, БД, Redis, RabbitMQ и метрик доступны внутри сети Docker.

```powershell
'from urllib.request import urlopen; print(urlopen("http://127.0.0.1:8000/catalog/books").read().decode())' |
  docker @catalogCompose exec -T catalog python -
docker @catalogCompose logs --tail 20 consumer
```

Чтобы остановить контейнеры этого стенда, используйте `docker @catalogCompose stop`. Данные стенда останутся доступны для следующего запуска.

## Подключение к командному стенду

- Перед запуском экземпляров API примените `alembic upgrade head` из образа с настроенным `CATALOG_DATABASE_URL`. Для реплики задайте `CATALOG_READ_DATABASE_URL`. Redis подключается через `REDIS_URL`.
- В контейнере consumer задайте `RABBITMQ_URL` и запустите `python -m app.consumer`. Он слушает `catalog.availability` из `library.events` и публикует отклонённые сообщения в `catalog.availability.dlq`. API и consumer предоставляют Prometheus-метрики по `/metrics` внутри сети.
- Для защищённых операций передайте `JWT_SECRET`, `JWT_ALGORITHM`, `INTERNAL_API_KEY`, `INTERNAL_GATEWAY_URL` и `TLS_CA_FILE` для доверенного CA стенда. Catalog локально проверяет JWT и роль, а затем запрашивает проверку сессии у Users по HTTPS.
- Для браузера Gateway раздаёт страницы из `frontend/catalog/` и общие `frontend/assets/`. Модуль использует `api()` и `getUser()` общего клиента в операциях сотрудников и при бронировании. Публичные запросы Catalog читают HTTP-заголовок `X-Catalog-Degraded` и показывают предупреждение при значении `standby` или `cache`. JSON сохраняет контрактный `stock.as_of`. Раздачу страниц и сохранение заголовка проверьте при интеграции Gateway. [Общий API и окружение](../docs/API.md), [Контракт JS-клиента](../docs/TASK_USERS.md)

## Что показать на защите

1. Создание книги с несколькими авторами и жанрами, публичный поиск, изменение одного поля и архивирование. У гостя архивная карточка возвращает `404`, сотрудник видит её с фильтром «Включить архив».
2. Поиск обращается к PostgreSQL при промахе Redis. Карточка хранится 300 секунд, поиск 60 секунд. Запись книги и обработка события меняют поколение ключей, чтобы следующему запросу не достался старый результат. При остановке primary публичный API может выдавать снимок с отметкой актуальности, а внутренний запрос и запись требуют primary.
3. Lending передаёт полный снимок. Consumer в одной транзакции отмечает `event_id` и применяет снимок только при большей `version`. При дубле он повторяет инвалидацию. При недоступности Redis ACK возможен после коммита с ограничением устаревания по TTL. Некорректное сообщение подтверждается после публикации в durable DLQ.
4. Покажите число тестов, запуск API, consumer и standby, два ответа на отказ primary и результат нагрузки. В браузере через общий Gateway снимите каталог, карточку с отметкой времени, форму сотрудника и результат бронирования.

## Измерения и проверки

Локальный тест поиска использует 50 000 синтетических изданий и планирует 56 запросов в секунду. Половина запросов обращается к заранее прогретым фильтрам, половина — к новым. Время включает HTTP из контейнера тестов до API внутри Docker.

```powershell
docker @catalogCompose run --rm tests python -m tests.benchmark
```

Контрольный прогон в Docker Desktop 3 декабря 2026 года

| Проверка | Результат |
|---|---|
| Поиск, 30 секунд | 1 680 запросов, фактически 55,96 запроса/с, 0 ошибок |
| p95 поиска | 379,53 мс при целевом пороге 2 с |
| p95 новых и повторных запросов | 458,52 и 222,31 мс соответственно |
| Серверные тесты и миграции | 18 тестов прошли, `alembic check` подтвердил соответствие моделей схеме |
| Контрактные тесты интерфейса | 5 тестов прошли, публичный список проверен с запущенным Catalog API |
| Остановка Redis | Каталог вернул HTTP 200 через PostgreSQL |
| Остановка primary | Кэш и реплика вернули HTTP 200 с признаком деградации, readiness перешёл в `degraded` |
| Перезапуск брокера и consumer | Подписка восстановилась, тест обработки событий прошёл после каждого перезапуска |

Результаты проверок отказов приведены для этого локального стенда. В pytest остаётся предупреждение Starlette об используемом тестовом HTTP-клиенте. Runtime по контракту использует `httpx`.

## Проверки на командном стенде

- С Динмухамедом проверить настоящий JWT, отзыв сессии и изменение роли через Users, загрузку общего клиента и стилей, а также совместный прогон поиска через Gateway.
- С Абулмансуром сверить тестовые сообщения, провести бронирование, выдачу и возврат и проследить доставку из реального Outbox до витрины Catalog.
- С Жанторе проверить маршрутизацию страниц каталога и API по HTTPS, внешний запрет `/catalog/internal/`, передачу `X-Catalog-Degraded`, доступность метрик в общей системе мониторинга и чтение с командной standby.
