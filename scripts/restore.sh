#!/bin/sh
# Put a backup back. THIS REPLACES THE CURRENT DATA.
#
#   sh restore.sh /backups/db-20261206-020000.dump [/backups/media-20261206-020000.tar.gz]
#
# Encrypted files (ending in .enc) need BACKUP_PASSPHRASE set to the same passphrase.
# Stop the web, worker and beat services first (see docs/OPERATIONS.md).
set -eu

[ $# -ge 1 ] || { echo "usage: restore.sh <db backup> [<media backup>]"; exit 2; }
export PGHOST="${PGHOST:-db}"
export PGPORT="${PGPORT:-5432}"
export PGUSER="${PGUSER:-${POSTGRES_USER:-o3}}"
export PGPASSWORD="${PGPASSWORD:-${POSTGRES_PASSWORD:-}}"
DB="${PGDATABASE:-${POSTGRES_DB:-o3_pms}}"
MEDIA_DIR="${MEDIA_DIR:-/media}"

if [ "${CONFIRM:-}" != "YES" ]; then
    printf "This will REPLACE all data in database '%s'. Type YES to continue: " "$DB"
    read -r answer
    [ "$answer" = "YES" ] || { echo "Cancelled."; exit 1; }
fi

plain() {   # prints the path of a readable copy of the file
    case "$1" in
        *.enc)
            [ -n "${BACKUP_PASSPHRASE:-}" ] || { echo "Set BACKUP_PASSPHRASE to open $1" >&2; exit 1; }
            out="$(mktemp)"
            openssl enc -d -aes-256-cbc -pbkdf2 -pass env:BACKUP_PASSPHRASE -in "$1" -out "$out"
            echo "$out" ;;
        *) echo "$1" ;;
    esac
}

dump="$(plain "$1")"
pg_restore --list "$dump" >/dev/null || { echo "That file is not a readable database backup."; exit 1; }
echo "Restoring the database..."
pg_restore --clean --if-exists --no-owner --no-privileges -d "$DB" "$dump"

if [ $# -ge 2 ]; then
    tarball="$(plain "$2")"
    echo "Restoring uploaded files..."
    mkdir -p "$MEDIA_DIR"
    tar -xzf "$tarball" -C "$MEDIA_DIR"
fi
echo "Done. Start the services again and check the data."
