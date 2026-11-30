#!/bin/sh
# Container start: back up the database, apply migrations, run the web server.
set -eu

DB=/data/tracker.db
BACKUPS=/data/backups
KEEP=5

mkdir -p "$BACKUPS"

if [ -f "$DB" ]; then
    stamp=$(date -u +%Y%m%dT%H%M%SZ)
    sqlite3 "$DB" ".backup '$BACKUPS/pre-start-$stamp.db'"
    echo "entrypoint: backed up $DB to $BACKUPS/pre-start-$stamp.db"
    # Keep only the $KEEP newest pre-start copies (timestamped names sort chronologically).
    ls -1 "$BACKUPS"/pre-start-*.db | sort -r | tail -n +$((KEEP + 1)) | while read -r old; do
        rm -f -- "$old"
    done
fi

alembic upgrade head

exec uvicorn tracker.app:app --host 0.0.0.0 --port 8000 \
    --proxy-headers --forwarded-allow-ips='*'
