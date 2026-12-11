# Мониторинг в кабинете администратора

Вкладка `/account#monitoring` доступна после входа с ролью `admin`. Браузер делает
запросы к двум маршрутам Users API через тот же HTTPS Gateway. Users проверяет
сессию и роль при каждом запросе. Источники могут работать независимо друг от друга.

| Режим | Готовность и HTTP | CPU и память | Логи |
| --- | --- | --- | --- |
| Только приложение | Источник выключен | Источник выключен | Источник выключен |
| Базовый Compose | Цели приложения не скрейпятся | cAdvisor, если доступны Docker-метки | С дополнением для Loki и Alloy |
| Расширенный локальный Compose | По одной цели Users, Catalog и Lending | Сумма по контейнерам сервиса в текущем Compose-проекте | Alloy → Loki, фильтр по проекту и сервису |
| VM3 | По одной цели каждого сервиса на VM1 и VM2 | Сумма по найденным контейнерам сервиса | Alloy → Loki, фильтр по сервису, узел указан в записях |

## Локальный запуск из PowerShell

Запускайте приложение из ветки с вкладкой мониторинга. Настройте его по
[README](README.md#запуск-интегрированной-библиотеки-из-чистого-клона).
В тот же локальный `.env` добавьте `GRAFANA_ADMIN_PASSWORD`. Для новой базы
сначала выполните миграции штатным скриптом. Используйте имя уже поднятого
проекта, если приложение было запущено раньше.

```powershell
$project = 'library-integrated'
.\scripts\start-library.ps1 -ProjectName $project
$files = @('-f','docker-compose.yml','-f','docker-compose.workers.yml','-f','docker-compose.nginx.yml','-f','docker-compose.frontend.yml','-f','docker-compose.monitoring.yml','-f','docker-compose.logging.yml','-f','docker-compose.monitoring.extended.yml')
docker compose -p $project @files config --quiet
docker compose -p $project @files up -d --build
docker compose -p $project @files ps
```

Адрес вкладки по умолчанию `https://localhost:8080/account#monitoring`. Кнопка
открывает `http://localhost:3000/` или заданный `GRAFANA_PUBLIC_URL`. Порт по
умолчанию можно заменить через `GRAFANA_HOST_PORT`. Users подключается по
внутренним Docker-адресам `http://prometheus:9090` и `http://loki:3100`.
`MONITORING_PROMETHEUS_URL` и `MONITORING_LOKI_URL` переопределяют адреса.
Пустое значение отключает соответствующий источник. Для базового режима
исключите последний файл из `$files`. Исключите также `docker-compose.logging.yml`,
если нужен запуск без Loki и Alloy.

В расширенном режиме RabbitMQ читает
[monitoring/rabbitmq/enabled_plugins](monitoring/rabbitmq/enabled_plugins).
Файл включает `rabbitmq_management` и `rabbitmq_prometheus`. Проверить цели
можно на `http://localhost:9090/targets`. Для первых расчётов частоты и p95
нужно дождаться нескольких сборов метрик и выполнить запросы к приложению.
В Docker Desktop cAdvisor получает Docker-метки через сокет containerd в
смонтированном `/rootfs/run/containerd/containerd.sock`. Переменная
`CADVISOR_CONTAINERD_SOCKET` задаёт другой путь внутри контейнера.

## Подключение к VM3

Для первичного развёртывания на Vagrant из текущей рабочей копии запустите
из корня проекта команду ниже. Docker Desktop собирает образы, скрипт загружает
их на VM1 и VM2 и подключает Users к источникам VM3. Токен Grafana создаётся
на VM3 и сохраняется в серверных файлах. Для повтора после сбоя на уже
запущенных ВМ добавьте `-SkipVagrantUp`.

```powershell
powershell -ExecutionPolicy Bypass -File .\infrastructure\deploy.ps1 -UseLocalImages
```

Prometheus на VM3 опубликован на `127.0.0.1:9090`. С VM1 и VM2 Users может
обращаться к нему через Grafana с UID источника `prometheus`.
[Прокси источника Grafana](https://grafana.com/docs/grafana/latest/developer-resources/api-reference/http-api/api-legacy/data_source/#data-source-proxy-calls)

Для ручной настройки создайте сервисную учётную запись Grafana с ролью Viewer и токеном.
Задайте настройки в `/opt/library/apps/.env` на обеих ВМ с Users.
Храните токен в этом файле с серверными секретами. Адрес в `GRAFANA_PUBLIC_URL`
должен быть доступен браузеру администратора.

```dotenv
MONITORING_PROMETHEUS_URL=http://192.168.56.13:3000/api/datasources/proxy/uid/prometheus
MONITORING_LOKI_URL=http://192.168.56.13:3100
GRAFANA_PUBLIC_URL=http://192.168.56.13:3000/
```

Задайте `MONITORING_PROMETHEUS_TOKEN` токеном сервисной учётной записи.
Для источников с Bearer-аутентификацией поддерживается также `MONITORING_LOKI_TOKEN`.
Существующий Loki принимает соединения из приватной сети стенда. Для VM3
оставьте `MONITORING_COMPOSE_PROJECT` пустым, поскольку текущие Alloy-агенты
помечают потоки `service`, `node`, `container` и `stream`.

После обновления `/opt/library/apps/compose.yml` из репозитория и выбора
`IMAGE_TAG` релиза примените конфигурацию на VM1 и VM2 последовательно.

```sh
cd /opt/library/apps
docker compose -f compose.yml -f workers.yml config --quiet
docker compose -f compose.yml -f workers.yml up -d --no-deps users frontend
```

## Метрики и фильтры API

Prometheus получает `probe_success` и `up` из задания `application-readiness`.
Метка `instance` указывает цель проверки, `node` различает реплики на ВМ.
Для HTTP используются `{users,catalog,lending}_http_requests_total` с метками
`route`, `method`, `status` и `{users,catalog,lending}_http_request_duration_seconds_bucket`.
Вкладка показывает частоту, долю 5xx и p95 за пять минут по репликам сервиса.
Из расчёта исключены `/metrics`, `/health/*` и запросы самой вкладки. CPU
отображается в ядрах по `container_cpu_usage_seconds_total`, память в МиБ по
`container_memory_working_set_bytes`. Контейнеры определяются по метке
`container_label_com_docker_compose_service`.

`GET /users/monitoring/summary` возвращает сводку и браузерный адрес Grafana.
`GET /users/monitoring/logs` принимает `service` (`users`, `catalog`, `lending`)
и `interval` (`15m`, `1h`, `6h`). Выдача ограничена 50 последними записями и
4000 символами на запись. Успешный ответ содержит статус `ok`, `disabled`
или `unavailable`. Запросы к обоим источникам формирует Users.
