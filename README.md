# Devops-BDiRVS
Проект Девопс тему №22: «Реализация микросервисной архитектуры системы управления библиотекой на основе Docker и Docker Compose».

# Devops-BDiRVS

## Описание проекта

Реализация микросервисной архитектуры системы управления библиотекой на основе Docker и Docker Compose.

Проект выполняется в рамках дисциплин «DevOps инженерия» и «БДиРВС».

## Архитектура

- Users Service — пользователи, авторизация и роли.
- Catalog Service — каталог книг, авторы и поиск.
- Lending Service — бронирование, выдача и возврат книг.

## Используемые технологии

- Python, FastAPI
- PostgreSQL
- Redis
- RabbitMQ, Transactional Outbox
- HTML, CSS, JavaScript
- Nginx
- Docker, Docker Compose
- Git, GitHub, GitHub Actions
- Prometheus, Grafana
- pytest

## Статус проекта

Проект находится на этапе подготовки инфраструктуры и разработки.

Инструкция по запуску будет дополнена после реализации компонентов.

## Запуск интегрированной библиотеки из чистого клона

Потребуются Docker Desktop / Docker Engine с Compose v2 и PowerShell 7 или Windows PowerShell 5.1.
Исходники Users, Catalog, Lending находятся прямо в репозитории; папка `.integration` **не нужна**.

```powershell
git clone --branch integration https://github.com/tvink2283221337-sys/Devops-BDiRVS.git
cd Devops-BDiRVS
Copy-Item .env.example .env
notepad .env
# Заполнить POSTGRES_*, USERS_DB_*, CATALOG_DB_*, LENDING_DB_*,
# REDIS_PASSWORD, RABBITMQ_DEFAULT_*, JWT_SECRET, INTERNAL_API_KEY,
# ADMIN_USERNAME, ADMIN_EMAIL (реальный домен, не .local), ADMIN_PASSWORD (8-128 символов).
# Не публикуйте .env в Git.
.\nginx\scripts\generate-certs.ps1
.\scripts\start-library.ps1 -ProjectName library-integrated
```

Скрипт запуска сначала поднимает PostgreSQL/Redis/RabbitMQ, выполняет миграции Alembic,
создаёт первого администратора, затем запускает три API, фоновые процессы, frontend и Nginx.
При первом запуске на **новом** томе PostgreSQL создаются роли и базы из `database/init/01-create-databases.sh`.
Повторная инициализация старых томов этим скриптом не производится; **не используйте `down -v`**.
Браузер: `https://localhost:8080/` (тестовый локальный сертификат). При занятом порте
8080 создайте локальный Compose override порта, не отключайте чужой стек.
Для исходников и CI предусмотрена проверка бронирования и сходимости остатков по RabbitMQ.
