# ВышBuild — ДЗ3 по КПО

ВышBuild — учебный сервис проверки студенческих сдач. Студент загружает ZIP,
сервис сохраняет артефакт, синхронно прогоняет эвристические проверки и
показывает отчёт. Преподаватель открывает сводку по заданию.

Стек: Flask, PostgreSQL, RustFS/S3, Docker Compose. Интерфейс — Jinja, без
отдельного фронтенда.

## Быстрый старт

```sh
docker compose up --build
```

UI: http://localhost:8080

Если 8080 занят:

```sh
GATEWAY_PORT=8081 docker compose up --build
```

### Демо-данные

```sh
DEMO_SEED=1 docker compose up --build
```

Создаёт 7 пользователей, две группы и пять заданий.

| Логин | Пароль | Роль |
|---|---|---|
| `admin` | `admin` | администратор |
| `teacher` | `teacher` | преподаватель |
| `assistant1` | `assistant1` | ассистент |
| `assistant2` | `assistant2` | ассистент |
| `student1` | `student1` | студент |
| `student2` | `student2` | студент |
| `student3` | `student3` | студент |

Группы: `KPO-2026-1`, `KPO-2026-2`. Задания: Rust, Go, Docker, Python 3, C++.

Демо-сценарий с реальными ZIP-сдачами:

```sh
scripts/demo_upload.sh
```

### Обычный запуск

Без `DEMO_SEED` создаётся только bootstrap-администратор из env:

```
BOOTSTRAP_ADMIN_LOGIN=admin
BOOTSTRAP_ADMIN_PASSWORD=admin
```

После этого пользователей и задания можно создать через админку.

### Сброс

```sh
docker compose down -v
docker compose up --build
```

Postgres init-скрипт выполняется только на пустом volume.

## Архитектура

```
client
  │ cookie + CSRF
  ▼
gateway ── gateway_db
  │  ├── file-service ── file_db ── S3 (RustFS)
  └── analysis ── analysis_db
```

| Сервис | Отвечает за |
|---|---|
| **Gateway** | пользователи, группы, задания, сдачи, auth, HTML UI, оркестрация и сводка |
| **File service** | артефакты, S3, presigned URL, скачивание |
| **Analysis** | проверки и хранение build report |

Postgres один контейнер, но три отдельные БД и три пользователя:
`gateway_db`, `file_db`, `analysis_db`. Общих таблиц и cross-DB FK нет.
RustFS — S3-совместимое хранилище; S3-креды есть только у File service
(и one-shot `s3-init`, который создаёт bucket). Analysis получает только
presigned URL.

В Analysis используются Template Method (`BaseCheck`), Strategy
(`LanguagePolicy`), Builder (`CheckPlanBuilder`). File и Gateway используют
Adapter для S3/HTTP и Repository для своей БД. Gateway — Facade/BFF.

## Сценарий сдачи

1. Студент открывает задание и загружает ZIP.
2. Gateway проверяет доступ, размер и то, что это действительно ZIP.
3. File service сохраняет артефакт в S3 и metadata в `file_db`.
4. Gateway создаёт сдачу и передаёт Analysis ссылку на артефакт.
5. Analysis скачивает архив, выполняет проверки и сохраняет отчёт.
6. Студент видит карточку результата; преподаватель открывает сводку.

Всё синхронно: клиент получает готовый отчёт в том же запросе.

## Проверки

Все проверки блокирующие: `success = all passed`. Код студента не запускается.

| Проверка | Что смотрит |
|---|---|
| `file_present` | файл не 0 байт |
| `size_limit` | ≤ 10 MB |
| `zip_valid` | ZIP открывается, не пустой и не зашифрован |
| `safe_archive` | нет traversal, absolute path, symlink, zip bomb |
| `source_files` | Rust/Go/Python/C++ исходники и нужный build-файл |
| `build_marker` | `Cargo.toml`, `go.mod`, `requirements.txt`, `pyproject.toml`, `Makefile` или `Dockerfile` |
| `run_marker` | `run.sh`, compose-файл или `Makefile` для C++ |
| `readme_present` | README в корне проекта |
| `no_binaries` | нет бинарников; `target/`, `vendor/`, `.git/`, `node_modules/`, `__pycache__/` игнорируются |
| `compose_valid` | compose-файл, если есть, является валидным YAML |

Поддерживаются языки `rust`, `go`, `python`, `cpp`, `any`.

## Если сервис упал

- **File/S3 недоступны при загрузке** → `503`, сдача не создаётся.
- **Analysis недоступен** → сдача сохраняется, API отдаёт ошибку с
  `submission_id`; есть повторная проверка.
- **Analysis/File недоступны при чтении** → `200`, отчёт или metadata
  временно отсутствуют, добавляется warning.
- **Повторная проверка упала** → старый отчёт не считается актуальным,
  пока retry не завершится успешно.
- **Сводка без Analysis** → `200 degraded`, без падения Gateway.
- **Gateway DB недоступна** → `503 DATABASE_UNAVAILABLE`.

## Роли и доступ

- `student=10`, `assistant=20`, `teacher=30`, `admin=100`.
- Студент видит задания своих групп и только свои сдачи.
- Assistant/teacher видят сдачи авторов из общих групп.
- Создатель задания видит все сдачи по нему.
- Admin видит всё.
- HTML-формы защищены CSRF; внутренние API — `X-Internal-Token`.

## API и UI

Полное описание API, ошибок и внутренних запросов — [`docs/api.md`](docs/api.md).

Ключевые JSON endpoints:

- `POST /api/auth/login`, `GET /api/me`;
- `GET /api/assignments`;
- `POST /api/submissions` (multipart ZIP);
- `GET /api/submissions/{id}`;
- `POST /api/submissions/{id}/analysis`;
- `GET /api/assignments/{id}/reports`;
- JSON-алиас: `GET /assignments/{id}/reports.json`;
- `GET /api/health`.

UI:

- `/assignments` — задания;
- `/assignments/{id}` — все попытки, фильтры, пагинация, жёлтая метка «В сводке»;
- `/submissions/{id}` — карточка отчёта;
- `/assignments/{id}/reports` — компактная сводка top-попыток;
- `/admin/users`, `/admin/groups`, `/admin/assignments`;
- `/health`.

Postman-коллекция: `postman/VyshBuild.postman_collection.json` (готовый export
v2.1, импорт проверен в web Postman). Environment не обязателен.

Скриншоты: [`docs/screenshots/`](docs/screenshots/).

## Тесты

```sh
.venv/bin/pytest -q
```

60 тестов: модульные проверки, Flask API с SQLite/фейками, конфигурация и
отдельный набор на падения сервисов (`tests/test_service_failures.py`).

Полный e2e на реальном Compose:

```sh
scripts/e2e.sh
```

Скрипт поднимает отдельный стек на 18080, запускает pytest и живые сценарии,
проверяет Analysis/File down, retry, полный `compose down/up` и сохранность
данных, затем всё удаляет.

## Конфигурация

Все переменные окружения, дефолты и правила переопределения:
[`docs/configuration.md`](docs/configuration.md). Пример — `.env.example`.

Значения читаются при создании приложения, поэтому env контейнера заменяет
дефолты.

## Логирование

Каждый сервис пишет JSON в stdout. Gateway генерирует `X-Request-ID` и
`X-Correlation-ID`, передаёт их дальше и возвращает в ответе. Логируются
создание сдачи, анализ, отчёты, retry, degraded-чтение и ошибки. Пароли,
internal token и presigned URL в логи не попадают.

Health: `/health/ready` — готовность конкретного сервиса, `/api/health` —
агрегированный статус через Gateway.

## Как делалась работа

Архитектуру и сценарии я продумывал сам: границы сервисов, хранение отчётов,
поведение при падениях, набор проверок. Часть кода, шаблонов и тестов
сгенерировал ИИ по этой архитектуре, но это был черновик, а не готовый
результат.

За мной был тщательный ревьюинг: я проходил по коду сервисов, проверял доступы,
обработку ошибок и деградацию, прогонял тесты и вручную сценарии с остановкой
File/Analysis/Postgres. README и интерфейс тоже переписывал под проект.

По ходу разработки я написал небольшое расширение для VS Code, чтобы удобнее
смотреть дерево файлов проекта.

## Что обдумал и отсек

- **Sandbox на nsjail отдельным bash-сервисом с очередью.** В ТЗ синхронный
  сценарий; очередь и брокер только усложнили бы проект.
- **Два сервиса вместо трёх, без хранения.** Тогда остался бы один бизнес-сервис
  и Gateway, а для ТЗ нужны ≥2 бизнес-сервиса + посредник. S3 сам по себе не
  бизнес-сервис.
- **Проверка только «файлы существуют».** Слишком просто; здесь хорошо работает
  Strategy для разных языков.
- **Другой язык вместо Python.** Python дал меньше кода и больше свободы для
  обёрток и архитектурных конструкций; в этой задаче важнее архитектура, а не
  работа с типами.
- **Своя микро-БД в каждом сервисе вместо одного Postgres.** Оставил один
  Postgres: он нормально держит запросы, и данные проще поддерживать в одном
  месте. Логически БД всё равно разделены на три.

## Ограничения

- Нет реальной сборки/тестов студенческого кода и sandbox.
- Нет Docker socket, privileged, nsjail, compose execution.
- Нет async/брокеров/очередей/202.
- `Idempotency-Key` для submit не реализован; заголовок не принимается (P1).
  Анализ идемпотентен по `submission_id`.
- Пагинация есть на странице задания, в сводке её нет.
- Нет метрик, circuit breaker и Alembic-миграций.
- Нет Swagger/OpenAPI: Postman достаточно по ТЗ.
- Cleanup orphan-артефактов только точечный.

## Структура

```
gateway/        Flask UI + API + оркестрация
file_service/   S3-хранилище и metadata
analysis/       проверки и отчёты
common/         логирование, ошибки, DB-хелперы
postgres/       init трёх БД
scripts/        demo/e2e/fixtures
postman/        коллекция
docs/           API, конфигурация, скриншоты
tests/          pytest
```
