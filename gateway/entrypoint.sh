#!/bin/sh
set -eu

flask --app wsgi db-init

if [ "${DEMO_SEED:-0}" = "1" ] || [ "${DEMO_SEED:-0}" = "true" ]; then
    flask --app wsgi seed-demo
else
    flask --app wsgi ensure-admin
fi

exec gunicorn \
    --bind 0.0.0.0:8000 \
    --workers "${GUNICORN_WORKERS:-2}" \
    --timeout "${GUNICORN_TIMEOUT:-90}" \
    --graceful-timeout 30 \
    wsgi:app
