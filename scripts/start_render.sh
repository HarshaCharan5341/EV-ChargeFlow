#!/bin/sh
set -eu

: "${FLASK_SECRET_KEY:?FLASK_SECRET_KEY must be configured with a stable secret}"

if [ -n "${CHARGEFLOW_ADMIN_USERNAME:-}" ] || [ -n "${CHARGEFLOW_ADMIN_EMAIL:-}" ] || [ -n "${CHARGEFLOW_ADMIN_PASSWORD:-}" ]; then
    python scripts/create_admin.py --from-env
fi

exec gunicorn --bind "0.0.0.0:${PORT:-10000}" --workers 1 --threads 2 --timeout 120 app:app
