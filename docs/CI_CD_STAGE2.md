# Этап 2 — GitHub Actions CI/CD

## Назначение

Workflow `.github/workflows/library-ci-cd.yml` создаёт **изолированный временный тестовый стенд** на GitHub-hosted Ubuntu runner. Он не подключается к личному ПК, не удаляет его базы данных и не использует реальные `.env`/сертификаты.

CI (Continuous Integration) выполняет: получение кода Users (`feature/users-service`), Catalog (`feature/catalog-service`), Lending (`feature/lending-service`); генерацию временных секретов и локального TLS CA; проверку Docker Compose; сборку всех образов; запуск PostgreSQL, Redis, RabbitMQ; три Alembic-миграции; создание первого администратора; запуск HTTPS Nginx; интеграционный тест цепочки "регистрация → книга → экземпляр → выдача → возврат". Тест также проверяет запрет прав читателя, закрытие внутреннего API, повторы с `Idempotency-Key`, историю выдачи.

CD (Continuous Delivery) после успешного CI на push в `feature/devops` или `main` публикует три Docker/OCI-образа в **GitHub Container Registry (GHCR)**. Образы получают теги `sha-<12 символов реального коммита ветки сервиса>` и `devops-latest`. Для авторизации используется встроенный `GITHUB_TOKEN` с разрешением `packages: write` исключительно в job публикации. Никаких постоянных токенов или паролей в репозиторий добавлять не нужно.

> Публикация в GHCR — доставка готовых артефактов, **не автоматическое развёртывание на VM**. Продакшн-развёртывание и Ansible на трёх ВМ относятся к этапу 4.

## Как запускать

1. Убедиться, что существуют ветки `feature/users-service`, `feature/catalog-service`, `feature/lending-service` и в каждой есть соответствующая директория `*-service/Dockerfile`.
2. Добавить файлы данного пакета в корень DevOps-репозитория; выполнить `git add .github/workflows/library-ci-cd.yml scripts/ci/prepare-sources.sh scripts/ci/generate-env.py scripts/ci/smoke.py docs/CI_CD_STAGE2.md`.
3. Выполнить `git commit -m "ci: add full library integration and GHCR delivery"`, `git push origin feature/devops`.
4. На GitHub открыть **Actions → Library integration CI and image delivery**. Проверить зелёный job `Compose build + full library smoke test`, затем три job `Publish ...`.
5. При первом использовании GHCR проверить, что организация разрешает Actions публиковать пакеты. Опубликованные образы отображаются в Packages репозитория/организации. GHCR по умолчанию может делать пакет приватным.

## Важные ограничения

- Пока workflow находится **только в `feature/devops`**, он автоматически запускается по push в эту ветку. Изменения в трёх ветках сервисов сами по себе **не запустят** этот workflow. После изменений товарищей следует сделать новый push в `feature/devops`; после интеграции в `main` можно настроить общие PR и триггеры. Для ручного запуска `workflow_dispatch` workflow должен присутствовать в default branch.
- Этап 2 не подменяет существующие юнит-тесты командных сервисов. Не удаляйте текущие workflow, пока не проверили их содержание.
- GitHub-hosted runner должен иметь доступ к трём веткам. Он получает их при каждом запуске, собирая и публикуя текущие SHA. Если товарищи меняют ветки во время прогона, коммит фиксируется для каждого runner по моменту `git fetch`; в критичных сценариях следует закрепить SHA в manifest.
- Проверки проходят на GitHub-hosted Ubuntu, а не на Вашем Windows Docker Desktop. Для завершения этапа требуется **реальный зелёный прогон GitHub Actions**, которого один только локальный синтаксис не заменяет.
- Изолированный test runner генерирует `.env` и сертификаты заново. Их **не коммитить**. Команда `docker compose down` из workflow выполняется только на одноразовом GitHub runner, без флага `-v`.

## Если CI падает

Откройте упавший job в Actions и посмотрите шаг и безопасные диагностические логи. Обычно причины — изменившийся Dockerfile/внутренний API, отсутствующий файл в ветке, ошибки миграции, ограничения GHCR/пакетов. Не копируйте в чат токены, пароли, весь `.env` или закрытые строки журналов.

## Использование на этапе 4

Ansible может получать опубликованные `ghcr.io/<owner>/devops-users:sha-...`, `devops-catalog`, `devops-lending` вместо ручной сборки на трёх ВМ. Для приватных образов потребуется безопасный способ авторизации на VM и защита реальных секретов. Обновление Compose-описания для pull из GHCR делается отдельно во время этапа 4.
