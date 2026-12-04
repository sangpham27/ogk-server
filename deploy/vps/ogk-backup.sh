#!/bin/sh
# Daily SQLite backup for the VPS deployment (docs/deployment/vps.md, "Backups").
# Install as /usr/local/sbin/ogk-backup (root:root, 0755); run by ogk-backup.service as user ogk.
#
# Uses SQLite's online backup API (`.backup`), which is safe while the app is running in WAL mode,
# checks the copy with PRAGMA integrity_check, and keeps 7 days of copies.
# The copies hold encrypted fields: they are unreadable without /etc/ogk/ogk.env.
set -eu
umask 077

SRC=/var/lib/ogk/ogk.sqlite3
DEST_DIR=/var/backups/ogk
KEEP_DAYS=7

STAMP=$(date -u +%Y%m%dT%H%M%SZ)
PART="$DEST_DIR/.ogk-$STAMP.sqlite3.part"
FINAL="$DEST_DIR/ogk-$STAMP.sqlite3"

trap 'rm -f "$PART"' EXIT

sqlite3 "$SRC" ".backup '$PART'"
result=$(sqlite3 "$PART" "PRAGMA integrity_check;")
if [ "$result" != "ok" ]; then
    echo "ogk-backup: integrity check failed for the new copy; nothing kept" >&2
    exit 1
fi
mv "$PART" "$FINAL"

# Older than KEEP_DAYS full days.
find "$DEST_DIR" -maxdepth 1 -type f -name 'ogk-*.sqlite3' -mtime "+$((KEEP_DAYS - 1))" -delete

echo "ogk-backup: wrote $(basename "$FINAL") ($(wc -c <"$FINAL") bytes)"
