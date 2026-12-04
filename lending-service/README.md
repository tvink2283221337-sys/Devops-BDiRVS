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

После проверки останови контейнер командой `docker stop lending-local`. Флаг `--rm` удалит остановленный контейнер. Образ `lending-service:local` можно использовать для повторного запуска.

## Автотесты

Инструкция запуска pytest в отдельном контейнере и пояснения к Dockerfile находятся в [DEFENSE_NOTES.md](DEFENSE_NOTES.md).
