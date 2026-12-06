#!/usr/bin/env bash
# Full isolated smoke test: build/up compose -> wait -> pytest -> live API scenario
# -> Analysis/File failure checks -> teardown.
#
# The main stack is not touched: this script uses its own compose project and port.
# Usage:
#   scripts/e2e.sh
#   KEEP=1 scripts/e2e.sh       # leave the e2e stack running
#   NO_BUILD=1 scripts/e2e.sh   # reuse existing images
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
PROJECT="${E2E_PROJECT:-vyshbuild-e2e}"
PORT="${E2E_PORT:-18080}"
BASE="http://127.0.0.1:${PORT}"
KEEP="${KEEP:-0}"
NO_BUILD="${NO_BUILD:-0}"
COMPOSE=(docker compose -p "$PROJECT" -f "$ROOT/docker-compose.yml")
TMP="$(mktemp -d "${TMPDIR:-/tmp}/vyshbuild-e2e.XXXXXX")"
LOG="$TMP/e2e.log"

export GATEWAY_PORT="$PORT"
export DEMO_SEED=1
export SESSION_SECRET="${SESSION_SECRET:-e2e-session-secret}"
export INTERNAL_TOKEN="${INTERNAL_TOKEN:-e2e-internal-token}"
export BOOTSTRAP_ADMIN_LOGIN=admin
export BOOTSTRAP_ADMIN_PASSWORD=admin

cleanup() {
    local code=$?
    if [[ "$KEEP" == "1" ]]; then
        echo
        echo "E2E stack left running: $BASE"
        echo "Compose project: $PROJECT"
        echo "Logs: $LOG"
    else
        "${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
    fi
    exit "$code"
}
trap cleanup EXIT

step() {
    printf '\n[%s] %s\n' "$(date +%H:%M:%S)" "$*"
}

fail() {
    echo
    echo "E2E FAILED"
    echo "Recent compose logs:"
    "${COMPOSE[@]}" logs --tail=80 || true
    exit 1
}

json() {
    python3 -m json.tool
}

wait_gateway() {
    local attempt
    for attempt in $(seq 1 90); do
        if [[ "$(curl -sS -o /dev/null -w '%{http_code}' "$BASE/health/ready" 2>/dev/null || true)" == "200" ]]; then
            return 0
        fi
        sleep 2
    done
    fail
}

wait_ready() {
    local attempt status
    for attempt in $(seq 1 90); do
        status="$(curl -sS "$BASE/api/health" 2>/dev/null | python3 -c 'import json,sys; print(json.load(sys.stdin).get("status",""))' 2>/dev/null || true)"
        if [[ "$status" == "ok" ]]; then
            return 0
        fi
        sleep 2
    done
    echo "dependencies did not become ready" >&2
    fail
}

login() {
    local login="$1" password="$2" cookie="$3"
    curl -fsS -c "$cookie" \
        -H 'Content-Type: application/json' \
        -d "{\"login\":\"$login\",\"password\":\"$password\"}" \
        "$BASE/api/auth/login"
}

csrf() {
    python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])'
}

assert_summary() {
    local assignment_id="$1" expected_total="$2" expected_passed="$3" expected_failed="$4"
    local cookie="$5" output="$TMP/summary.json"
    curl -fsS -b "$cookie" "$BASE/api/assignments/$assignment_id/reports" > "$output"
    python3 - "$output" "$expected_total" "$expected_passed" "$expected_failed" <<'PY'
import json, sys
path, total, passed, failed = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), int(sys.argv[4])
data = json.load(open(path))
actual = (data["total"], data["passed"], data["failed"])
expected = (total, passed, failed)
assert actual == expected, f"summary mismatch: expected {expected}, got {actual}"
assert data["degraded"] is False, "summary unexpectedly degraded"
PY
}

step "Starting isolated compose project '$PROJECT' on port $PORT"
"${COMPOSE[@]}" down -v --remove-orphans >/dev/null 2>&1 || true
if [[ "$NO_BUILD" == "1" ]]; then
    "${COMPOSE[@]}" up -d >"$LOG" 2>&1 || { cat "$LOG"; fail; }
else
    "${COMPOSE[@]}" up -d --build >"$LOG" 2>&1 || { cat "$LOG"; fail; }
fi

step "Waiting for Gateway and dependencies"
wait_gateway
wait_ready
echo "Gateway: $BASE"

step "Running pytest"
if [[ -x "$ROOT/.venv/bin/pytest" ]]; then
    "$ROOT/.venv/bin/pytest" -q
else
    python3 -m pytest -q
fi

step "Running live demo uploads"
BASE_URL="$BASE" "$ROOT/scripts/demo_upload.sh" >"$TMP/demo.log" 2>&1 || {
    cat "$TMP/demo.log"
    fail
}
grep -E '^UPLOAD:' "$TMP/demo.log" || true

step "Checking reports and top-attempt summary"
TEACHER_COOKIE="$TMP/teacher-cookie.txt"
login teacher teacher "$TEACHER_COOKIE" >/dev/null
ASSIGNMENTS="$(curl -fsS -b "$TEACHER_COOKIE" "$BASE/api/assignments")"
RUST_ID="$(python3 -c 'import json,sys; a=json.load(sys.stdin)["assignments"]; print(next(x["id"] for x in a if x["language"]=="rust"))' <<<"$ASSIGNMENTS")"
PYTHON_ID="$(python3 -c 'import json,sys; a=json.load(sys.stdin)["assignments"]; print(next(x["id"] for x in a if x["language"]=="python"))' <<<"$ASSIGNMENTS")"
CPP_ID="$(python3 -c 'import json,sys; a=json.load(sys.stdin)["assignments"]; print(next(x["id"] for x in a if x["language"]=="cpp"))' <<<"$ASSIGNMENTS")"
assert_summary "$RUST_ID" 3 2 1 "$TEACHER_COOKIE"
assert_summary "$PYTHON_ID" 1 1 0 "$TEACHER_COOKIE"
assert_summary "$CPP_ID" 1 1 0 "$TEACHER_COOKIE"
echo "Rust: 3 students, 2 OK, 1 FAIL; Python/C++: OK"

curl -fsS -b "$TEACHER_COOKIE" "$BASE/assignments/$RUST_ID/reports.json" > "$TMP/alias.json"
python3 - "$TMP/alias.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
assert (data["total"], data["passed"], data["failed"]) == (3, 2, 1)
PY
echo "JSON alias: OK"

step "Checking Analysis failure isolation"
STUDENT_COOKIE="$TMP/student-cookie.txt"
STUDENT_LOGIN="$(login student1 student1 "$STUDENT_COOKIE")"
STUDENT_CSRF="$(csrf <<<"$STUDENT_LOGIN")"
"${COMPOSE[@]}" stop analysis >/dev/null
sleep 2

curl -fsS "$BASE/api/health" > "$TMP/degraded-health.json"
python3 - "$TMP/degraded-health.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
assert data["status"] == "degraded", data
assert data["checks"]["analysis"]["status"] == "down", data
assert data["checks"]["file_service"]["status"] == "up", data
PY

curl -fsS -b "$TEACHER_COOKIE" "$BASE/api/assignments/$RUST_ID/reports" > "$TMP/degraded-summary.json"
python3 - "$TMP/degraded-summary.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
assert data["degraded"] is True, data
assert data["warnings"], data
PY

UPLOAD_CODE="$(curl -sS -b "$STUDENT_COOKIE" \
    -H "X-CSRF-Token: $STUDENT_CSRF" \
    -F "assignment_id=$RUST_ID" \
    -F "file=@$ROOT/fixtures/archives/valid_rust.zip" \
    -o "$TMP/analysis-down.json" -w '%{http_code}' \
    "$BASE/api/submissions")"
[[ "$UPLOAD_CODE" == "503" ]] || { cat "$TMP/analysis-down.json"; fail; }
SID="$(python3 -c 'import json,sys; e=json.load(sys.stdin)["error"]; assert e["code"]=="ANALYSIS_UNAVAILABLE"; print(e["submission_id"])' < "$TMP/analysis-down.json")"
echo "Analysis down: 503 and submission saved ($SID)"

"${COMPOSE[@]}" start analysis >/dev/null
wait_ready
curl -fsS -b "$STUDENT_COOKIE" \
    -H "X-CSRF-Token: $STUDENT_CSRF" \
    -X POST \
    "$BASE/api/submissions/$SID/analysis" > "$TMP/retry.json"
python3 - "$TMP/retry.json" <<'PY'
import json, sys
data = json.load(open(sys.argv[1]))
assert data["submission"]["status"] == "analyzed", data
assert data["report"]["success"] is True, data
PY
echo "Analysis recovery/retry: OK"

step "Checking File service failure isolation"
"${COMPOSE[@]}" stop file-service >/dev/null
sleep 2
FILE_CODE="$(curl -sS -b "$STUDENT_COOKIE" \
    -H "X-CSRF-Token: $STUDENT_CSRF" \
    -F "assignment_id=$RUST_ID" \
    -F "file=@$ROOT/fixtures/archives/valid_rust.zip" \
    -o "$TMP/file-down.json" -w '%{http_code}' \
    "$BASE/api/submissions")"
[[ "$FILE_CODE" == "503" ]] || { cat "$TMP/file-down.json"; fail; }
python3 -c 'import json,sys; e=json.load(sys.stdin)["error"]; assert e["code"]=="FILE_STORAGE_UNAVAILABLE"' < "$TMP/file-down.json"
echo "File down: 503 FILE_STORAGE_UNAVAILABLE"

"${COMPOSE[@]}" start file-service >/dev/null
wait_ready
echo "File recovery: OK"

step "Checking full compose down/up and data persistence"
"${COMPOSE[@]}" down >/dev/null 2>&1
"${COMPOSE[@]}" up -d >/dev/null 2>&1
wait_gateway
wait_ready

TEACHER_COOKIE="$TMP/teacher-after-restart-cookie.txt"
login teacher teacher "$TEACHER_COOKIE" >/dev/null
ASSIGNMENTS="$(curl -fsS -b "$TEACHER_COOKIE" "$BASE/api/assignments")"
RUST_ID="$(python3 -c 'import json,sys; a=json.load(sys.stdin)["assignments"]; print(next(x["id"] for x in a if x["language"]=="rust"))' <<<"$ASSIGNMENTS")"
assert_summary "$RUST_ID" 3 2 1 "$TEACHER_COOKIE"
echo "Full down/up: data and reports persisted; Gateway healthy"

echo
echo "E2E OK: compose, pytest, live flows, degraded reads, failure recovery and full restart passed."
