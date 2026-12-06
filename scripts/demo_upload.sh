#!/usr/bin/env bash
# Demo: log in as three students, upload real ZIP fixtures, print reports and the teacher summary.
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE_URL="${BASE_URL:-http://localhost:8080}"
STUDENT_LOGIN="${STUDENT_LOGIN:-student1}"
STUDENT_PASSWORD="${STUDENT_PASSWORD:-$STUDENT_LOGIN}"
SECOND_STUDENT_LOGIN="${SECOND_STUDENT_LOGIN:-student2}"
SECOND_STUDENT_PASSWORD="${SECOND_STUDENT_PASSWORD:-$SECOND_STUDENT_LOGIN}"
THIRD_STUDENT_LOGIN="${THIRD_STUDENT_LOGIN:-student3}"
THIRD_STUDENT_PASSWORD="${THIRD_STUDENT_PASSWORD:-$THIRD_STUDENT_LOGIN}"
TEACHER_LOGIN="${TEACHER_LOGIN:-teacher}"
TEACHER_PASSWORD="${TEACHER_PASSWORD:-$TEACHER_LOGIN}"

python3 "$ROOT/scripts/build_fixtures.py" >/dev/null
ARCHIVES="$ROOT/fixtures/archives"
TMP="$(mktemp -d)"
trap 'rm -rf "$TMP"' EXIT

pretty() {
    python3 -m json.tool
}

login() {
    local login="$1" password="$2" cookie="$3"
    curl -fsS -c "$cookie" \
        -H 'Content-Type: application/json' \
        -d "{\"login\":\"$login\",\"password\":\"$password\"}" \
        "$BASE_URL/api/auth/login"
}

find_assignment() {
    local language="$1"
    python3 -c '
import json, sys
language = sys.argv[1]
assignments = json.load(sys.stdin)["assignments"]
for assignment in assignments:
    if assignment["language"] == language:
        print(assignment["id"])
        break
else:
    raise SystemExit(f"no assignment for language {language}")
' "$language"
}

upload() {
    local cookie="$1" csrf="$2" assignment_id="$3" file="$4" label="$5"
    echo
    echo "================================================================"
    echo "UPLOAD: $label"
    echo "================================================================"
    curl -sS -b "$cookie" \
        -H "X-CSRF-Token: $csrf" \
        -F "assignment_id=$assignment_id" \
        -F "file=@$file" \
        "$BASE_URL/api/submissions" | pretty
}

TEACHER_COOKIE="$TMP/teacher-cookies.txt"
login "$TEACHER_LOGIN" "$TEACHER_PASSWORD" "$TEACHER_COOKIE" >/dev/null
ASSIGNMENTS="$(curl -fsS -b "$TEACHER_COOKIE" "$BASE_URL/api/assignments")"
RUST_ID="$(find_assignment rust <<<"$ASSIGNMENTS")"
GO_ID="$(find_assignment go <<<"$ASSIGNMENTS")"
PYTHON_ID="$(find_assignment python <<<"$ASSIGNMENTS")"
CPP_ID="$(find_assignment cpp <<<"$ASSIGNMENTS")"
DOCKER_ID="$(find_assignment any <<<"$ASSIGNMENTS")"

echo "Assignments: rust=$RUST_ID go=$GO_ID python=$PYTHON_ID cpp=$CPP_ID docker=$DOCKER_ID"

FIRST_COOKIE="$TMP/student1-cookies.txt"
FIRST_LOGIN_JSON="$(login "$STUDENT_LOGIN" "$STUDENT_PASSWORD" "$FIRST_COOKIE")"
FIRST_CSRF="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])' <<<"$FIRST_LOGIN_JSON")"

upload "$FIRST_COOKIE" "$FIRST_CSRF" "$RUST_ID" "$ARCHIVES/valid_rust.zip" "$STUDENT_LOGIN: valid Rust project"
upload "$FIRST_COOKIE" "$FIRST_CSRF" "$RUST_ID" "$ARCHIVES/invalid_no_readme.zip" "$STUDENT_LOGIN: Rust without README (red report)"
upload "$FIRST_COOKIE" "$FIRST_CSRF" "$RUST_ID" "$ARCHIVES/invalid_binary.zip" "$STUDENT_LOGIN: Rust with app.exe (red report)"
upload "$FIRST_COOKIE" "$FIRST_CSRF" "$PYTHON_ID" "$ARCHIVES/valid_python.zip" "$STUDENT_LOGIN: valid Python 3 project"
upload "$FIRST_COOKIE" "$FIRST_CSRF" "$CPP_ID" "$ARCHIVES/valid_cpp.zip" "$STUDENT_LOGIN: valid C++ project with Makefile"

SECOND_COOKIE="$TMP/student2-cookies.txt"
SECOND_LOGIN_JSON="$(login "$SECOND_STUDENT_LOGIN" "$SECOND_STUDENT_PASSWORD" "$SECOND_COOKIE")"
SECOND_CSRF="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])' <<<"$SECOND_LOGIN_JSON")"

upload "$SECOND_COOKIE" "$SECOND_CSRF" "$RUST_ID" "$ARCHIVES/valid_rust.zip" "$SECOND_STUDENT_LOGIN: valid Rust project"
upload "$SECOND_COOKIE" "$SECOND_CSRF" "$RUST_ID" "$ARCHIVES/invalid_no_run.zip" "$SECOND_STUDENT_LOGIN: Rust without run marker (red report)"
upload "$SECOND_COOKIE" "$SECOND_CSRF" "$GO_ID" "$ARCHIVES/valid_go.zip" "$SECOND_STUDENT_LOGIN: valid Go project"

THIRD_COOKIE="$TMP/student3-cookies.txt"
THIRD_LOGIN_JSON="$(login "$THIRD_STUDENT_LOGIN" "$THIRD_STUDENT_PASSWORD" "$THIRD_COOKIE")"
THIRD_CSRF="$(python3 -c 'import json,sys; print(json.load(sys.stdin)["csrf_token"])' <<<"$THIRD_LOGIN_JSON")"

upload "$THIRD_COOKIE" "$THIRD_CSRF" "$RUST_ID" "$ARCHIVES/invalid_compose.zip" "$THIRD_STUDENT_LOGIN: Rust with broken compose (red report)"
upload "$THIRD_COOKIE" "$THIRD_CSRF" "$DOCKER_ID" "$ARCHIVES/valid_docker.zip" "$THIRD_STUDENT_LOGIN: Docker-only project"

echo
echo "================================================================"
echo "NON-ZIP UPLOAD (expected 400)"
echo "================================================================"
curl -sS -o /dev/null -w 'HTTP %{http_code}\n' -b "$FIRST_COOKIE" \
    -H "X-CSRF-Token: $FIRST_CSRF" \
    -F "assignment_id=$RUST_ID" \
    -F "file=@$ROOT/fixtures/not_a_zip.txt" \
    "$BASE_URL/api/submissions"

echo
echo "================================================================"
echo "TEACHER SUMMARY: rust assignment"
echo "================================================================"
curl -fsS -b "$TEACHER_COOKIE" "$BASE_URL/api/assignments/$RUST_ID/reports" | pretty
