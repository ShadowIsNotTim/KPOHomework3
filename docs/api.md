# API ВышBuild

Базовая точка входа: `http://localhost:8080`.

Все `/api/*`-ответы — JSON. Ошибки — единый конверт:

```json
{
  "error": {
    "code": "ANALYSIS_UNAVAILABLE",
    "message": "analysis is unavailable",
    "service": "analysis",
    "retryable": true,
    "request_id": "…",
    "submission_id": "…"
  }
}
```

`submission_id` появляется, если сдача уже сохранена, но анализ не удался.
`X-Request-ID` возвращается в заголовке; если передать свой — он будет использован.
`X-Correlation-ID` по умолчанию равен request id.

## Аутентификация

Сессия хранится в подписанной HttpOnly cookie. Для HTML-форм CSRF передаётся полем
`csrf_token`; для JSON API — заголовком `X-CSRF-Token`.

### POST /api/auth/login

```json
{ "login": "student1", "password": "student1" }
```

Ответ:

```json
{
  "user": {
    "id": "…",
    "login": "student1",
    "role": 10,
    "role_name": "студент",
    "groups": [{ "id": "…", "name": "KPO-2026-1" }]
  },
  "csrf_token": "…"
}
```

После логина cookie сохраняется клиентом автоматически. Демо-пользователи описаны в README.

### GET /api/me

Возвращает текущего пользователя. Требует авторизации.

### POST /api/auth/logout

Требует `X-CSRF-Token`. Возвращает `{ "status": "ok" }`.

## Задания

### GET /api/assignments

Список доступных заданий. Студент видит задания своих групп; staff/admin — все.

```json
{
  "assignments": [
    {
      "id": "…",
      "title": "ДЗ-1 Rust",
      "description": "…",
      "language": "rust",
      "groups": ["KPO-2026-1", "KPO-2026-2"],
      "can_submit": true,
      "can_view_summary": false,
      "submission_count": 3,
      "latest_submission": {
        "id": "…",
        "status": "analyzed",
        "created_at": "…"
      }
    }
  ]
}
```

## Сдачи

### POST /api/submissions

`multipart/form-data`:

| Поле | Тип | Обязательно |
|---|---|---|
| `assignment_id` | text | да |
| `file` | file | да, ZIP ≤ 10 MB |

Заголовок: `X-CSRF-Token: …`.

Успех — `201`:

```json
{
  "submission": {
    "id": "…",
    "assignment_id": "…",
    "assignment_title": "ДЗ-1 Rust",
    "user_id": "…",
    "user_login": "student1",
    "artifact_id": "…",
    "status": "analyzed",
    "created_at": "…"
  },
  "report": {
    "submission_id": "…",
    "assignment_id": "…",
    "success": true,
    "status": "passed",
    "summary": "Все проверки пройдены (10/10). Проект выглядит собираемым.",
    "checks": [
      { "name": "zip_valid", "status": "passed", "message": "ZIP корректный, записей: 8" }
    ],
    "found_build_files": ["Cargo.toml", "run.sh"],
    "created_at": "…"
  }
}
```

Доменная проверка с `success=false` — это всё равно `201`, не 5xx.

Ошибки:

| HTTP | code | Когда |
|---|---|---|
| 400 | `INVALID_ARCHIVE` | не ZIP / пустой файл |
| 400 | `CSRF_INVALID` | нет/неверный CSRF |
| 403 | `ACCESS_DENIED` | студент не в группе задания; staff пытается сдавать |
| 413 | `FILE_TOO_LARGE` | больше лимита |
| 503 | `FILE_STORAGE_UNAVAILABLE` | File/S3 недоступны; сдача не создана |
| 503/502/504 | `ANALYSIS_*` | Analysis недоступен; сдача сохранена, `submission_id` в ошибке |
| 503 | `DATABASE_UNAVAILABLE` | БД Gateway недоступна |

### GET /api/submissions/{submission_id}

Доступ: автор, admin, создатель задания, staff из общих групп.

```json
{
  "submission": { "…": "…" },
  "artifact": {
    "artifact_id": "…",
    "original_name": "work.zip",
    "size_bytes": 1024,
    "sha256": "…"
  },
  "report": { "…": "…" },
  "warnings": []
}
```

Если Analysis лежит, Gateway отвечает `200`, `report: null`, а в `warnings`
добавляет пояснение. Это degraded-read, а не ошибка чтения сдачи.

Если последняя повторная проверка завершилась ошибкой, `report` тоже `null`:
старый отчёт не считается актуальным, пока retry не завершится успешно.

### POST /api/submissions/{submission_id}/analysis

Повторный/принудительный анализ. Требует `X-CSRF-Token`.
Report обновляется по `submission_id` (idempotent upsert), новый report не создаётся.

Ответ — как у `GET /api/submissions/{id}`. При недоступном Analysis — ошибка
с `submission_id`, сдача остаётся в статусе `analysis_failed`.

## Сводка

### GET /api/assignments/{assignment_id}/reports

То же самое доступно по алиасу `GET /assignments/{assignment_id}/reports.json`.

Доступ: admin, создатель задания, assistant/teacher из групп задания.
Студенту — `403`.

Сводка содержит **по одной актуальной (top) попытке на студента**:
последняя успешная, если она есть, иначе последняя сдача.
Все попытки смотрятся на странице задания.

```json
{
  "assignment_id": "…",
  "total": 3,
  "passed": 2,
  "failed": 1,
  "degraded": false,
  "warnings": [],
  "items": [
    {
      "submission_id": "…",
      "user_login": "student1",
      "created_at": "…",
      "status": "analyzed",
      "report": {
        "success": true,
        "status": "passed",
        "summary": "…",
        "checks": []
      }
    }
  ]
}
```

Если Analysis недоступен: `200`, `degraded: true`, `warnings` непустой,
`items[*].report = null`. Gateway не отдаёт 5xx на чтение сводки.
`total` — количество студентов с актуальной попыткой.

HTML-страница задания `/assignments/{id}` поддерживает фильтры и пагинацию по всем
попыткам: `?student=<login>&status=passed|failed|missing&page=2`.
HTML-сводка `/assignments/{id}/reports` фильтров не имеет и остаётся компактной
top-выжимкой.

## Health

### GET /health/ready

Только БД Gateway. Используется Docker healthcheck. `200` / `503`.

### GET /api/health

Агрегированный статус Gateway + File + Analysis.

```json
{
  "status": "ok|degraded|down",
  "service": "gateway",
  "checks": {
    "database": { "status": "up" },
    "file_service": { "status": "up", "latency_ms": 1.2 },
    "analysis": { "status": "down", "error": "ConnectionError", "latency_ms": 1.0 }
  }
}
```

`degraded` возвращается с `200`: Gateway жив, но зависимость недоступна.
`down` — `503` (БД Gateway).

## HTML

- `/login`, `/logout`
- `/assignments`, `/assignments/{id}`
- `/submissions/{id}` — карточка билда
- `/assignments/{id}/reports` — сводка
- `/admin/users`, `/admin/groups`, `/admin/assignments`
- `/health`

## Внутренние API (не публикуются наружу)

Все `/internal/*` требуют `X-Internal-Token`.

### File service

- `POST /internal/artifacts` — multipart `file`
- `GET /internal/artifacts/{id}` — metadata
- `GET /internal/artifacts/{id}/url?ttl=900` — presigned GET, TTL 60–1800
- `GET /internal/artifacts/{id}/download` — поток для Gateway
- `DELETE /internal/artifacts/{id}` — компенсация
- `/health`, `/health/ready` (DB + S3)

### Analysis

- `POST /internal/analyses`
  `{submission_id, assignment_id, artifact_url, profile: {language}, force}`
- `GET /internal/reports/{submission_id}`
- `GET /internal/reports?assignment_id=…`
- `/health`, `/health/ready` (DB)

## Postman

Импортируйте:

- `postman/VyshBuild.postman_collection.json` — это уже готовый export v2.1;
- `postman/VyshBuild.postman_environment.json` — опционально. Коллекция
  самодостаточна: `baseUrl` и CSRF-переменные хранятся в collection variables.

Порядок: `01 Login as student` → `02 Me` → `03 List assignments` →
`04 Upload ZIP` → `05 Get submission` → `06 Retry analysis` →
`07 Login as teacher` → `08 Assignment summary` → `09 Gateway health` →
`10 Gateway readiness` → `11 Logout`.

Коллекция плоская и ASCII-only; `src` файла в Upload ZIP пустой — файл нужно
выбрать вручную в Postman, чтобы импорт не зависел от локального пути.

Upload использует `fixtures/archives/valid_rust.zip`; перед запуском выполните:

```sh
python3 scripts/build_fixtures.py
```

Если Postman не находит файл, выберите его вручную в form-data запроса Upload ZIP.
Если порт 8080 занят и вы поднимали `GATEWAY_PORT=8081`, поменяйте `baseUrl`
в коллекции на `http://localhost:8081`.

## curl-пример

```sh
python3 scripts/build_fixtures.py
COOKIE=$(mktemp)
LOGIN=$(curl -sS -c "$COOKIE" -H 'Content-Type: application/json' \
  -d '{"login":"student1","password":"student1"}' \
  http://localhost:8080/api/auth/login)
CSRF=$(python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])' <<<"$LOGIN")
AID=$(curl -sS -b "$COOKIE" http://localhost:8080/api/assignments | \
  python3 -c 'import json,sys; a=json.load(sys.stdin)["assignments"]; print(next(x["id"] for x in a if x["language"]=="rust"))')
curl -sS -b "$COOKIE" -H "X-CSRF-Token: $CSRF" \
  -F "assignment_id=$AID" \
  -F "file=@fixtures/archives/valid_rust.zip" \
  http://localhost:8080/api/submissions | python3 -m json.tool
```
