#!/usr/bin/env bash
# Automated encrypted PostgreSQL backup (Phase 2, Workstream 2L).
#
# Usage (host cron, e.g. hourly):
#   0 * * * * /opt/ai-calling/scripts/backup_db.sh >> /var/log/ai-calling-backup.log 2>&1
#
# Required env (put in /etc/ai-calling-backup.env and `set -a; . …; set +a` from cron):
#   DATABASE_URL            postgres DSN (managed Postgres: also enable provider PITR!)
#   BACKUP_DIR              local staging dir (independent disk if possible)
#   BACKUP_GPG_RECIPIENT    GPG key id — dumps hold ALL lead PII + transcripts; never store
#                           them unencrypted
# Optional:
#   BACKUP_REMOTE           rclone remote (e.g. "r2:ai-calling-backups") for the OFFSITE copy
#   BACKUP_RETENTION_DAYS   local retention (default 14)
#
# Success marker: $BACKUP_DIR/last_success — its mtime is the "last good backup" the
# freshness check reads. A monitoring alert on age > 2× the cron cadence catches silent
# failures (2L: backup success monitoring).
#
# RESTORE: docs/operations/BACKUP_RESTORE.md — NEVER restore into an environment with live
# carrier credentials or a running celery_beat (the retry sweep would dial real leads).
set -euo pipefail

: "${DATABASE_URL:?DATABASE_URL required}"
: "${BACKUP_DIR:?BACKUP_DIR required}"
: "${BACKUP_GPG_RECIPIENT:?BACKUP_GPG_RECIPIENT required — backups must be encrypted}"
RETENTION_DAYS="${BACKUP_RETENTION_DAYS:-14}"

mkdir -p "$BACKUP_DIR"
stamp="$(date -u +%Y%m%dT%H%M%SZ)"
out="$BACKUP_DIR/ai-calling-$stamp.dump.gpg"

# Custom-format dump (pg_restore-able, parallel, compressed) piped straight into GPG —
# plaintext never touches disk.
pg_dump --format=custom --no-owner --dbname="$DATABASE_URL" \
  | gpg --batch --yes --encrypt --recipient "$BACKUP_GPG_RECIPIENT" --output "$out"

# Integrity sanity: an encrypted dump smaller than 1KB is a failed dump, not a backup.
size=$(stat -c%s "$out" 2>/dev/null || stat -f%z "$out")
if [ "$size" -lt 1024 ]; then
  echo "ERROR: dump suspiciously small ($size bytes) — treating as failure" >&2
  rm -f "$out"
  exit 1
fi

# Offsite copy (independent location — a host loss must not take the backups with it).
if [ -n "${BACKUP_REMOTE:-}" ]; then
  rclone copy "$out" "$BACKUP_REMOTE/db/" --error-on-no-transfer
fi

# Local retention prune (offsite retention is governed on the remote/bucket policy).
find "$BACKUP_DIR" -name "ai-calling-*.dump.gpg" -mtime "+$RETENTION_DAYS" -delete

touch "$BACKUP_DIR/last_success"
echo "OK $stamp $(basename "$out") ${size}B"
