#!/usr/bin/env sh
# PostgreSQL backup to S3.  Run from the project root on the host (needs aws CLI and docker).
# Usage: sh scripts/backup.sh
set -eu

TIMESTAMP=$(date -u +%Y%m%dT%H%M%SZ)
BACKUP_FILE="qevn-${TIMESTAMP}.sql.gz"
CONTAINER=$(docker compose ps -q db | head -1)

echo "▸ Dumping qevn database into ${BACKUP_FILE}…"
docker exec "${CONTAINER}" pg_dump -U qevn qevn | gzip > "/tmp/${BACKUP_FILE}"

echo "▸ Uploading to s3://${BACKUP_S3_BUCKET:-qevn-backups}/${BACKUP_S3_PREFIX:-pg-backups/}${BACKUP_FILE}…"
aws s3 cp "/tmp/${BACKUP_FILE}" "s3://${BACKUP_S3_BUCKET:-qevn-backups}/${BACKUP_S3_PREFIX:-pg-backups/}${BACKUP_FILE}" \
  --sse AES256

rm "/tmp/${BACKUP_FILE}"
echo "✓ Backup complete: ${BACKUP_FILE}"
