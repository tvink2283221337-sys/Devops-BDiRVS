# API — обязательные контракты v1.0

Все пути ниже относительно `https://localhost:8080` (на стенде адрес Gateway). Префиксы из БДиРВС: `/users`, `/catalog`, `/lending`; пометка **Б** = один из 10 исходных маршрутов. Формат JSON UTF-8. ID — целые числа BIGINT (в демонстрационных данных в безопасном для JS диапазоне); UUID — строки. Время ISO 8601 UTC. Отсутствующее nullable поле в ответе — null. Успех: 200, создание 201; logout 204 без тела. Списки: `{"items":[...],"total":42,"page":1,"page_size":20}`; page>=1, page_size 1..100, по умолчанию 20. Стабильная сортировка с id как последним ключом. Ошибка: `{"error":{"code":"COPY_NOT_AVAILABLE","message":"Экземпляр недоступен","details":{}}}`. 400 — бизнес-валидация, 401 — нет действительной сессии, 403 — нет прав, 404 — не найдено, 409 — конфликт, 422 — неверные поля, 429 — rate limit, 503 — зависимость недоступна. FastAPI handlers приводят ошибки к этому формату; секреты не возвращать. Для связи между сервисами httpx (connect 2 с, общий сетевой бюджет ~5 с; не повторять запись без того же ключа). Swagger каждого сервиса по `/{service}/docs`, OpenAPI `/{service}/openapi.json`.

## Авторизация (единый контракт)

`Authorization: Bearer <access_token>`; HS256 (`JWT_SECRET`, общий секрет только в закрытом окружении). JWT claims: `sub` — строка ID, `role` — reader/librarian/admin, `sid` — UUID сессии, `jti` — UUID токена, `iat`, `exp`, `iss=library-system`, `aud=library-api`. Access 30 мин; refresh — непрозрачный случайный секрет 7 дней, ротация; хранить только хеш. Login/refresh устанавливают HttpOnly Secure SameSite=Strict cookie `refresh_token`, Path=/users; access только в памяти JS (после перезагрузки refresh). Logout удаляет cookie и отзывает сессию. Пароли Argon2id, 8–128 символов; не логировать пароль/токены. Логин 3–64 символа, уникальность без учёта регистра. На всех защищённых действиях локально проверить подпись/claims/роль, затем проверить актуальность сессии (Users делает локально, Catalog/Lending — внутренний endpoint). При недоступности проверки 503, не разрешать операцию. Смена роли/пароля, блокировка отзывают сессии. Клиентский UI не является границей безопасности.

Внутренние запросы идут по HTTPS через внутренний Gateway (`INTERNAL_GATEWAY_URL`, порт 8443 на приватной сети), заголовок `X-Internal-Key: <INTERNAL_API_KEY>`. Внешний Nginx запрещает `/users/internal/`, `/catalog/internal/`, `/lending/internal/`; сервисы сами проверяют ключ. TLS доверие через локальный CA/сертификат, не `verify=False`. Все сервисы слушают HTTP 8000 только в закрытой сети. `GET /health/live`, `/health/ready`, `/metrics` — инфраструктурные маршруты напрямую по приватной сети, не публичные.

## Users Service

Роли: R=reader, L=librarian, A=admin, Auth=любая авторизованная, Public=всем. A включает права L.

| Метод и путь | Доступ | Тело / результат |
|---|---|---|
| **Б** POST /users/register | Public | username, email, password, first_name, last_name, middle_name?, phone? → User (201); роль только reader |
| **Б** POST /users/login | Public | username, password → Token + cookie |
| POST /users/refresh | cookie | без тела → Token + новая cookie |
| POST /users/logout | cookie или Auth | без тела → 204; отзывается текущая сессия |
| **Б** GET /users/me | Auth | → User |
| PATCH /users/me | Auth | first_name?, last_name?, middle_name?, phone?, email?, username? → User; только разрешённые поля |
| POST /users/me/password | Auth | old_password, new_password → {"ok":true}; отзыв сессий, новый вход |
| GET /users/readers | L/A | q?, page, page_size → список User (только readers) |
| GET /users/readers/{id} | L/A | → User |
| GET /users | A | q?, role?, is_active?, page, page_size → список User |
| PATCH /users/{id} | A | role?, is_active? → User; архивирование/блокировка без DELETE, отзыв сессий |
| POST /users/{id}/archive | A | без тела → User; is_active=false, archived_at=now |
| POST /users/internal/auth/validate | internal | user_id, session_id, role → {"valid":true} либо 401/403 |
| GET /users/internal/readers/{id} | internal | → {"id":1,"role":"reader","is_active":true}; для проверки выдачи |

Защита от случайной блокировки/понижения последнего активного admin. Заглушка восстановления/подтверждения почты только текст «Пока недоступно», без фальшивой верификации. User: `{id,username,email,first_name,last_name,middle_name,phone,role,is_active,archived_at,created_at}` (никаких хешей). Token: `{"access_token":"...","token_type":"bearer","expires_in":1800,"user":{...}}`.

## Catalog Service

| Метод и путь | Доступ | Тело / результат |
|---|---|---|
| **Б** GET /catalog/books | Public | q?, author?, isbn?, genre?, year?, language?, available? (bool), page, page_size → список Book |
| **Б** GET /catalog/books/{id} | Public | → Book; архивная книга 404 |
| **Б** POST /catalog/books | L/A | BookWrite → Book (201) |
| PATCH /catalog/books/{id} | L/A | подмножество BookWrite → Book |
| POST /catalog/books/{id}/archive | L/A | без тела → Book |
| GET /catalog/staff/books | L/A | q?, archived? (bool), page, page_size → список Book, включая архив при запросе |
| GET /catalog/genres | Public | page,page_size → список {id,name} |
| GET /catalog/internal/books/{id} | internal | → {id,title,archived_at}; проверка на primary, 404 если нет |

BookWrite (POST): title, authors (массив строк, минимум 1), genres (массив строк, допустимо пустой), publication_year, language; isbn?, description?, publisher?, cover_url?. PATCH меняет только переданные поля; null допустим только для nullable. Справочники Author/Genre создаются или переиспользуются по нормализованному имени в транзакции; разные авторы с одинаковым именем в учебной версии не различаются. Обложка — только http(s) URL, браузер загружает сам, backend не скачивает; отсутствующая/битая — заглушка. Book: те же поля + id, archived_at, created_at, updated_at, stock `{total,available,version,as_of}`. Наличие — предварительный снимок, не гарантия брони. `q` ищет название и автора; фильтры комбинируются AND; сортировка title,id. Публично только неархивированные. Ключи Redis: `catalog:book:<id>:<generation>`, `catalog:search:<generation>:<hash_of_normalized_query>`; единая generation увеличивается после изменения книги/витрины, TTL карточки 300 с, поиска 60 с; при Redis недоступен — DB fallback, не падать; если generation исчезла, использовать новый случайный namespace, не старые ключи. В случае сбоя инвалидации старые данные ограничены TTL, повторная доставка должна повторить инвалидацию. Время снимка отображать, при деградации — предупреждение. Для AP-чтения при отказе primary — сохранённая витрина на standby/доступный кэш; не использовать устаревший снимок для подтверждения записи.

## Lending Service

На каждом POST/PATCH мутации ниже (кроме других сервисов) обязателен `Idempotency-Key` UUID; при повторе тот же ключ и тело. Бронирование идёт по book_id, не по copy_id. Все изменения состояния — транзакция по DATABASE.md. Списки персональных операций получают reader_id только из JWT, не от клиента. Для history читателя можно показать название по каталогу; ID сохраняются даже у архивных книг.

| Метод и путь | Доступ | Тело / результат |
|---|---|---|
| POST /lending/copies | L/A | book_id, quantity (1..1000), condition → {items:[Copy]} (201) |
| GET /lending/copies | L/A | book_id?, status?, page,page_size → список Copy |
| PATCH /lending/copies/{id} | L/A | condition?, status? (available/damaged/written_off) → Copy; не менять active |
| **Б** POST /lending/reservations | R | book_id → Reservation (201) |
| **Б** GET /lending/reservations/my | R | status?, page,page_size → список Reservation |
| POST /lending/reservations/{id}/cancel | R владелец | без тела → Reservation |
| GET /lending/reservations | L/A | reader_id?, book_id?, status?, page,page_size → список Reservation |
| **Б** POST /lending/loans | L/A | reader_id, copy_id, reservation_id? → Loan (201); если ready-бронь есть — id обязателен и соответствует |
| **Б** POST /lending/loans/{id}/return | L/A | condition, note? → Loan |
| POST /lending/loans/{id}/extend | R владелец или L/A | без тела → Loan |
| GET /lending/loans/my | R | status?, page,page_size → список Loan |
| GET /lending/loans | L/A | reader_id?, status?, page,page_size → список Loan |
| GET /lending/violations/my | R | page,page_size → список Violation |
| GET /lending/violations | L/A | reader_id?, kind?, page,page_size → список Violation |
| GET /lending/readers/{id}/summary | L/A | → {active_loans,active_reservations,overdue_loans,overdue_count,damage_count} |

Объекты ответов (поля по DATABASE.md; даты ISO, nullable null):
- Copy: id, book_id, inventory_code, status, condition, created_at. Код `LIB-<id>` (сервер заранее получает следующий ID из последовательности и вставляет запись с этим ID и кодом; уникальный).
- Reservation: id, reader_id, book_id, copy_id, status, created_at, ready_at, expires_at, closed_at, queue_position (1-based только waiting, иначе null). Позиция вычисляется FIFO, не хранится отдельно.
- Loan: id, reader_id, copy_id, book_id (из Copy), reservation_id, issued_by, returned_by, issued_at, due_at, returned_at, extension_count, condition_at_issue, condition_at_return, return_note, status.
- Violation: id, reader_id, loan_id, kind, created_at, recorded_by, note. Статус книги и лимиты перепроверяются сервером. Отсутствие права на чужую запись — 403/404; стабильные коды конфликтов: `RESERVATION_LIMIT`, `DUPLICATE_RESERVATION`, `LOAN_LIMIT`, `OVERDUE_LOAN`, `COPY_NOT_AVAILABLE`, `QUEUE_EXISTS`, `EXTENSION_NOT_ALLOWED`, `IDEMPOTENCY_CONFLICT`.

## RabbitMQ — один контракт для Lending и Catalog

- Exchange `library.events` (topic, durable). Routing key = event_type. Очередь `catalog.availability` (durable), binding `#` на этот exchange. Persistent messages, publisher confirms + mandatory (unroutable не считать доставленным); consumer manual ACK после DB commit + инвалидации кэша либо явно безопасного режима отказа с TTL. Повторы с backoff, ошибки видимы в логах/метриках; poison message хранить в durable DLQ `catalog.availability.dlq`, не удалять молча. Повторная обработка после исправления; outage не должен терять Outbox.
- Типы: `copy.created`, `copy.status_changed`, `reservation.created` (добавлено для waiting), `reservation.ready`, `reservation.cancelled`, `reservation.expired`, `loan.created`, `loan.returned`. Продление не меняет наличие; история в lending_db. Если одна операция создаёт несколько событий, все несут финальный снимок той же версии. Не пересылать персональные данные читателей.
- Пример полного тела (schema_version=1, UUID event_id, поля обязательны):

```json
{
  "schema_version": 1,
  "event_id": "550e8400-e29b-41d4-a716-446655440000",
  "event_type": "reservation.ready",
  "occurred_at": "2026-12-02T13:00:00Z",
  "book_id": 42,
  "version": 7,
  "stock": {"total": 3, "available": 0}
}
```

Publisher читает pending outbox (`FOR UPDATE SKIP LOCKED`, небольшие batch, сетевые тайм-ауты), подтверждённые брокером записи отмечает published_at; сбой — rollback/новая попытка. Consumer в одной транзакции записывает processed_events (unique) и обновляет availability **только при входящей version > текущей**; повторные/устаревшие события не меняют остаток. `as_of=occurred_at`. При повторной доставке после DB commit инвалидация всё равно выполняется. Брокер/consumer запускаются с повторным подключением. Outbox — источник доставки, Lending — источник истинного наличия. Тестировать отключение брокера, повтор, перестановку сообщений, перезапуск процессов.

## Общие переменные окружения (имена фиксированы)

| Переменная | Назначение |
|---|---|
| POSTGRES_USER, POSTGRES_PASSWORD | bootstrap PostgreSQL (из существующего .env.example); не использовать как логины сервисов |
| USERS_DB_USER / USERS_DB_PASSWORD / USERS_DATABASE_URL | доступ Users к users_db |
| CATALOG_DB_USER / CATALOG_DB_PASSWORD / CATALOG_DATABASE_URL | доступ Catalog к catalog_db primary |
| CATALOG_READ_DATABASE_URL | необязательный standby для fallback чтения |
| LENDING_DB_USER / LENDING_DB_PASSWORD / LENDING_DATABASE_URL | доступ Lending к lending_db |
| RABBITMQ_DEFAULT_USER, RABBITMQ_DEFAULT_PASS, RABBITMQ_URL | брокер (не guest в стенде) |
| REDIS_PASSWORD, REDIS_URL | кэш |
| JWT_SECRET, JWT_ALGORITHM | HS256, один секрет для подписания/проверки; случайный ≥32 байт |
| INTERNAL_API_KEY, INTERNAL_GATEWAY_URL, TLS_CA_FILE | внутренние вызовы; доверенный сертификат |
| APP_PORT | 8080 (HTTPS Gateway) |
| ADMIN_USERNAME, ADMIN_EMAIL, ADMIN_PASSWORD | создание первого admin; только Users bootstrap |
| SERVICE_NAME, LOG_LEVEL | наблюдаемость |

Строки подключения строить с корректным URL-encoding паролей. Реальные .env, приватные ключи, backup и секреты только локально/в GitHub Secrets; `.env.example` содержит placeholders. Сервисы получают только необходимые переменные. В тестовой среде отдельные фиктивные секреты, никакой production-доступ из PR.
