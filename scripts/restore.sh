#!/usr/bin/env sh
# Restore a qevn database backup from S3.
# Usage: BACKUP_KEY=pg-backups/qevn-20260101T120000Z.sql.gz sh scripts/restore.sh
set -eu

BACKUP_KEY="${BACKUP_KEY:?Set BACKUP_KEY to the S3 object path, e.g. pg-backups/qevn-20260101T120000Z.sql.gz}"
LOCAL_FILE="/tmp/$(basename "${BACKUP_KEY}")"
CONTAINER=$(docker compose ps -q db | head -1)

echo "▸ Downloading s3://${BACKUP_S3_BUCKET:-qevn-backups}/${BACKUP_KEY}…"
aws s3 cp "s3://${BACKUP_S3_BUCKET:-qevn-backups}/${BACKUP_KEY}" "${LOCAL_FILE}"

echo "▸ Dropping and recreating qevn database…"
docker exec -e PGPASSWORD="${POSTGRES_PASSWORD:-qevn-local-only}" "${CONTAINER}" \
  psql -U qevn -d postgres -c "DROP DATABASE IF EXISTS qevn; CREATE DATABASE qevn;"

echo "▸ Restoring from ${LOCAL_FILE}…"
gunzip -c "${LOCAL_FILE}" | docker exec -i "${CONTAINER}" psql -U qevn -d qevn

rm "${LOCAL_FILE}"
echo "✓ Restore complete. Run 'docker compose restart api worker' to reconnect services."
