#!/usr/bin/env sh
# POSIX twin of test-backend.ps1: disposable qevn_test database, dropped after the run.
set -eu
cd "$(dirname "$0")/.."
DB_URL=$(docker compose exec -T api printenv DATABASE_URL | tr -d '\r' | sed 's#/qevn$#/qevn_test#')
docker compose exec -T db psql -U qevn -d postgres -c "DROP DATABASE IF EXISTS qevn_test" -c "CREATE DATABASE qevn_test" >/dev/null
trap 'docker compose exec -T db psql -U qevn -d postgres -c "DROP DATABASE IF EXISTS qevn_test" >/dev/null' EXIT
MSYS_NO_PATHCONV=1 docker compose run --rm --no-deps -T -e DATABASE_URL="$DB_URL" -e MIGRATIONS_DIR=/db/migrations \
  -v "$(pwd -W 2>/dev/null || pwd)/backend:/app" -v "$(pwd -W 2>/dev/null || pwd)/db:/db:ro" -w /app api \
  sh -c "pip install -q -r requirements.txt 2>&1 | tail -1; python -m app.migrate && python -m pytest -p no:cacheprovider -v $*"
