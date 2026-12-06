#!/bin/sh
# O3 backups: a copy of the database and of the uploaded files (receipts, agreements, photos).
#
#   sh backup.sh once   take one backup now
#   sh backup.sh loop   take one every day at BACKUP_HOUR (this is what docker compose runs)
#
# Needs: pg_dump, pg_restore, tar (all in the postgres image). openssl only if you set a passphrase.
set -eu

BACKUP_DIR="${BACKUP_DIR:-/backups}"
MEDIA_DIR="${MEDIA_DIR:-/media}"
KEEP_DAYS="${BACKUP_KEEP_DAYS:-30}"
HOUR="${BACKUP_HOUR:-2}"
export PGHOST="${PGHOST:-db}"
export PGPORT="${PGPORT:-5432}"
export PGUSER="${PGUSER:-${POSTGRES_USER:-o3}}"
export PGPASSWORD="${PGPASSWORD:-${POSTGRES_PASSWORD:-}}"
DB="${PGDATABASE:-${POSTGRES_DB:-o3_pms}}"

say() { echo "[backup $(date '+%Y-%m-%d %H:%M:%S')] $*"; }

# With a passphrase the files are encrypted, which matters because they contain personal data and
# the two-factor secrets. KEEP THE PASSPHRASE SAFE: without it the backups cannot be opened.
protect() {
    if [ -n "${BACKUP_PASSPHRASE:-}" ]; then
        command -v openssl >/dev/null || { say "openssl is missing, cannot encrypt"; return 1; }
        openssl enc -aes-256-cbc -pbkdf2 -salt -pass env:BACKUP_PASSPHRASE -in "$1" -out "$1.enc"
        rm -f "$1"
        echo "$1.enc"
    else
        echo "$1"
    fi
}

backup_once() {
    mkdir -p "$BACKUP_DIR"
    stamp="$(date '+%Y%m%d-%H%M%S')"
    work="$BACKUP_DIR/.work-$stamp"
    mkdir -p "$work"
    trap 'rm -rf "$work"' EXIT

    say "dumping database $DB"
    pg_dump -Fc -d "$DB" -f "$work/db-$stamp.dump"
    pg_restore --list "$work/db-$stamp.dump" >/dev/null   # proves the dump can be read back

    if [ -d "$MEDIA_DIR" ]; then
        say "archiving uploaded files"
        tar -czf "$work/media-$stamp.tar.gz" -C "$MEDIA_DIR" .
    fi

    for file in "$work"/*; do
        final="$(protect "$file")"
        mv "$final" "$BACKUP_DIR/$(basename "$final")"
    done
    rm -rf "$work"
    trap - EXIT

    # Only after everything above worked: record it, then tidy up old backups.
    date '+%Y-%m-%dT%H:%M:%S%z' > "$BACKUP_DIR/LAST_OK"
    find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'db-*' -o -name 'media-*' \) \
        -mtime +"$KEEP_DAYS" -delete
    say "done: $(ls "$BACKUP_DIR" | grep -c "^db-") database backup(s) kept"
}

seconds_until_next_run() {
    now_h="$(date +%H | sed 's/^0//')"; now_m="$(date +%M | sed 's/^0//')"; now_s="$(date +%S | sed 's/^0//')"
    now=$(( ${now_h:-0} * 3600 + ${now_m:-0} * 60 + ${now_s:-0} ))
    target=$(( HOUR * 3600 ))
    wait=$(( target - now ))
    [ "$wait" -le 0 ] && wait=$(( wait + 86400 ))
    echo "$wait"
}

case "${1:-once}" in
    once) backup_once ;;
    loop)
        say "backups will run every day at ${HOUR}:00 and be kept for ${KEEP_DAYS} days"
        # First start: take a backup straight away, so you are not unprotected until 2 a.m.
        [ -f "$BACKUP_DIR/LAST_OK" ] || backup_once || say "BACKUP FAILED - check the messages above"
        while true; do
            sleep "$(seconds_until_next_run)"
            backup_once || say "BACKUP FAILED - check the messages above"
            sleep 60   # never run twice in the same minute
        done
        ;;
    *) echo "usage: backup.sh once|loop"; exit 2 ;;
esac
