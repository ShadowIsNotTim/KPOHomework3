# Конфигурация

Все сервисы читают переменные окружения при создании приложения. Значения,
переданные контейнеру, заменяют дефолты. Для тестов `create_app` дополнительно
принимает явные overrides.

Локальный пример: скопировать `.env.example` в `.env` и поправить значения.
Не коммитьте `.env` и реальные секреты.

## Gateway

| Переменная | Назначение | Default |
|---|---|---|
| `GATEWAY_PORT` | публикуемый порт | `8080` |
| `DATABASE_URL` | БД Gateway | `sqlite:///gateway.db` |
| `SESSION_SECRET` | подпись cookie | dev-secret |
| `SESSION_COOKIE_SECURE` | cookie только по HTTPS | `false` |
| `BOOTSTRAP_ADMIN_LOGIN` | логин первого admin | `admin` |
| `BOOTSTRAP_ADMIN_PASSWORD` | пароль первого admin | `admin` |
| `DEMO_SEED` | заполнить пустую БД демо-данными | `0` |
| `INTERNAL_TOKEN` | auth между сервисами | dev-token |
| `FILE_SERVICE_URL` | внутренний URL File service | `http://localhost:8001` |
| `ANALYSIS_URL` | внутренний URL Analysis | `http://localhost:8002` |
| `FILE_TIMEOUT_SECONDS` | timeout File client | `30` |
| `ANALYSIS_TIMEOUT_SECONDS` | timeout Analysis client | `60` |
| `HEALTH_TIMEOUT_SECONDS` | timeout health-запросов | `3` |
| `MAX_UPLOAD_MB` | лимит ZIP | `10` |
| `ASSIGNMENT_PAGE_SIZE` | попыток на странице задания | `20` |
| `LOG_LEVEL` | уровень логов | `INFO` |

## File service

| Переменная | Назначение | Default |
|---|---|---|
| `DATABASE_URL` | БД File service | `sqlite:///file.db` |
| `INTERNAL_TOKEN` | внутренний auth | dev-token |
| `MAX_UPLOAD_MB` | лимит файла | `10` |
| `PRESIGN_TTL_SECONDS` | TTL presigned URL | `900` |
| `S3_ENDPOINT` | RustFS endpoint | `http://localhost:9000` |
| `S3_BUCKET` | bucket | `vyshbuild` |
| `S3_ACCESS_KEY` | S3 access key | `rustfsadmin` |
| `S3_SECRET_KEY` | S3 secret key | `rustfsadmin` |
| `S3_REGION` | регион | `us-east-1` |
| `LOG_LEVEL` | уровень логов | `INFO` |

`S3_ACCESS_KEY` и `S3_SECRET_KEY` не передаются в Gateway и Analysis.
`S3_INIT_ATTEMPTS` управляет числом попыток one-shot `s3-init` (default `60`).

## Analysis

| Переменная | Назначение | Default |
|---|---|---|
| `DATABASE_URL` | БД отчётов | `sqlite:///analysis.db` |
| `INTERNAL_TOKEN` | внутренний auth | dev-token |
| `MAX_UPLOAD_MB` | лимит скачиваемого артефакта | `10` |
| `DOWNLOAD_CONNECT_TIMEOUT` | connect timeout скачивания | `5` |
| `DOWNLOAD_READ_TIMEOUT` | read timeout скачивания | `30` |
| `MAX_UNCOMPRESSED_MB` | лимит распакованного архива | `100` |
| `MAX_ARCHIVE_FILES` | лимит файлов в архиве | `1000` |
| `MAX_COMPRESSION_RATIO` | лимит compression ratio | `100` |
| `LOG_LEVEL` | уровень логов | `INFO` |

## PostgreSQL

Один контейнер `postgres:16-alpine`, три БД и три пользователя. Переменные для
docker-compose:

| Переменная | Default |
|---|---|
| `POSTGRES_PASSWORD` | `postgres` |
| `GATEWAY_DB_PASSWORD` | `gateway` |
| `FILE_DB_PASSWORD` | `file_service` |
| `ANALYSIS_DB_PASSWORD` | `analysis` |

Init-скрипт `postgres/init/01-databases.sh` выполняется только при первом старте
volume. После изменения схемы или паролей нужен `docker compose down -v`.

## Приоритет значений

1. Явные `config_overrides` в тестах/коде.
2. Переменные окружения контейнера (включая shell, `docker compose` env).
3. `.env`-файл, который подхватывает Docker Compose.
4. Дефолты в `*/app/config.py`.

Для локального запуска без Docker переменные нужно экспортировать вручную.
