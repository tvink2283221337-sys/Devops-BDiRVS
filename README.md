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

Интеграционная ветка содержит три сервиса, Frontend, распределённый стенд и проверки эксплуатации.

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

Вкладка администратора `https://localhost:8080/account#monitoring` показывает
готовность сервисов, доступные метрики из Prometheus и логи из Loki. Обычный
скрипт запуска поднимает приложение. Команды включения мониторинга локально
и настройки доступа с VM1/VM2 к источникам на VM3 описаны в
[инструкции по мониторингу](README_MONITORING_EXTENDED.md).

## Финальная командная интеграция

Один HTTPS Gateway раздаёт Frontend и маршрутизирует запросы к Users,
Catalog и Lending. Каждый сервис владеет своей базой в кластере PostgreSQL.
Lending публикует изменения фонда из транзакционного outbox в RabbitMQ.
Catalog обновляет витрину доступности и использует Redis для кеша. На
распределённом стенде есть две реплики каждого API, два Gateway, одна
записывающая реплика PostgreSQL и одна streaming standby.

### Адреса и эксплуатация

| Компонент | Адрес |
| --- | --- |
| Локальный Compose | `https://localhost:8080/` |
| Два шлюза стенда | `https://192.168.56.11:8080/`, `https://192.168.56.12:8080/` |
| Frontend | `/users/index.html`, `/catalog/index.html`, `/catalog/book.html?id=ID`, `/catalog/staff.html`, `/lending/index.html` |
| Grafana на VM3 | `http://192.168.56.13:3000/` в приватной сети |
| Prometheus на VM3 | `http://127.0.0.1:9090/` из VM3 |
| Loki на VM3 | `http://192.168.56.13:3100/` в приватной сети |

Скопируйте [.env.example](.env.example) в локальный `.env` и задайте отдельные
учётные записи PostgreSQL, Redis, RabbitMQ, настройки первого администратора,
`JWT_SECRET` и `INTERNAL_API_KEY`. Доверьте лабораторный CA клиентам HTTPS.
Для проверки ветки до слияния используйте
`git clone --branch feature/final-integration-devops <адрес-репозитория>`.
Приведённые выше команды Compose предназначены для нового экземпляра среды.
На текущей топологии используйте
[`site-post-failover.yml`](infrastructure/ansible/site-post-failover.yml)
и инструкции по [Failover](infrastructure/FAILOVER.md) и
[Backup/PITR](infrastructure/BACKUP_PITR.md).

Prometheus собирает метрики и readiness, Grafana показывает их через
provisioned datasource. Alloy передаёт логи контейнеров в Loki. Физические
копии и WAL находятся на VM3. PostgreSQL Primary работает на VM2, standby
на VM1. Контракты проекта описаны в [API.md](docs/API.md),
[DATABASE.md](docs/DATABASE.md) и [TECHNICAL_SPEC.md](docs/TECHNICAL_SPEC.md).

### CI/CD и образы

[Workflow интеграции](.github/workflows/library-ci-cd.yml) запускается на чистом
GitHub runner. Он генерирует временное окружение и TLS, собирает четыре
образа, применяет миграции и запускает сквозные проверки API и остатков
через RabbitMQ. Публикация GHCR идёт после успешного тестового развёртывания
на доверенных ветках, с тегом `sha-<12 символов коммита>`. Pull Request
запускает проверку с правами чтения.

Во время исходной интеграционной проверки стенд использовал
`ghcr.io/tvink2283221337-sys/devops-{users,catalog,lending,frontend}:sha-dded2e25e4aa`.
Все четыре манифеста проверены. Сборка, миграции и оба smoke-теста этого SHA
подтверждены [запуском 47906682540](https://github.com/tvink2283221337-sys/Devops-BDiRVS/actions/runs/47906682540).
Запуски для новых SHA доступны в
[истории CI рабочей ветки](https://github.com/tvink2283221337-sys/Devops-BDiRVS/actions/workflows/library-ci-cd.yml?query=branch%3Afeature%2Ffinal-integration-devops).

На действующих VM1 и VM2 последовательно развёрнут релиз
`sha-d655be820eb7`. Манифесты всех четырёх образов и публикация
подтверждены [запуском 48063042086](https://github.com/tvink2283221337-sys/Devops-BDiRVS/actions/runs/48063042086).
Полный сценарий Chromium прошёл через оба рабочих HTTPS Gateway.
Тег `sha-dded2e25e4aa` и снимки конфигурации сохранены для отката.
Для повторной проверки этого релиза используйте тег Ansible `app_release`
в `site-post-failover.yml`. Команды, результаты и порядок отката
приведены в [протоколе финальной интеграции](docs/FINAL_INTEGRATION.md).

### Проверки и ограничения

[Протокол финальной интеграции](docs/FINAL_INTEGRATION.md) содержит результаты
Chromium, k6, конкурентной брони, инфраструктурных проверок и проверок
чистого клона. [Сценарии k6](load-tests/README.md) включают полный профиль
по ТЗ и отдельный профиль для малого стенда.

На текущих ВМ выделено по 1 vCPU, 1 ГБ RAM и 1 ГБ swap. Публичный Gateway
ограничивает запросы с одного IP. Замеры малого стенда относятся к его
текущему набору данных. Для полного профиля с 50 000 изданий, 150 000
экземпляров и 20 000 читателей нужен отдельный стенд и согласованный
генератор нагрузки.
