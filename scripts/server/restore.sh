#!/usr/bin/env bash
# Restore the database (and optionally the media) from backup.sh files.
#
#   sudo bash /opt/rentbook/scripts/server/restore.sh latest
#   sudo bash /opt/rentbook/scripts/server/restore.sh /opt/rentbook-backups/db-20261221-033000.dump \
#       [/opt/rentbook-backups/media-20261221-033000.tar.gz]
#
# "latest" restores the newest nightly database dump and media archive. Before
# anything is replaced a pre-restore backup of the current data is taken, so a
# restore can itself be undone. The site is down for the duration (usually a minute).
#
# Options: --yes skips the confirmation; --no-safety-backup skips the pre-restore
# backup (only when the current database is too broken to dump).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib.sh
source "$SCRIPT_DIR/lib.sh"

BACKUP_DIR="${BACKUP_DIR:-/opt/rentbook-backups}"
assume_yes=""
safety_backup="yes"
args=()
for arg in "$@"; do
    case "$arg" in
        --yes) assume_yes="yes" ;;
        --no-safety-backup) safety_backup="" ;;
        -h | --help) sed -n '2,15p' "$0"; exit 0 ;;
        *) args+=("$arg") ;;
    esac
done

newest() {
    find "$BACKUP_DIR" -maxdepth 1 -type f -name "$1" ! -name '*pre-restore*' -printf '%T@ %p\n' \
        | sort -n | tail -n 1 | cut -d' ' -f2-
}

if [ "${args[0]:-}" = "latest" ]; then
    db_file="$(newest 'db-*.dump')"
    media_file="$(newest 'media-*.tar.gz')"
else
    db_file="${args[0]:-}"
    media_file="${args[1]:-}"
fi

[ -n "$db_file" ] || fail "Give a database dump to restore, or 'latest'. See --help."
[ -f "$db_file" ] || fail "Database dump not found: $db_file"
[ -z "$media_file" ] || [ -f "$media_file" ] || fail "Media archive not found: $media_file"
dc exec -T db pg_restore --list < "$db_file" > /dev/null || fail "$db_file is not a readable dump."

echo "About to REPLACE the live data with:"
echo "  database: $db_file"
echo "  media:    ${media_file:-(not restored, current media kept)}"
if [ -z "$assume_yes" ]; then
    read -r -p "Type RESTORE to continue: " answer
    [ "$answer" = "RESTORE" ] || fail "Cancelled; nothing was changed."
fi

if [ -n "$safety_backup" ]; then
    step "Backing up the current data first"
    BACKUP_TAG=pre-restore BACKUP_SKIP_OFFSITE=1 bash "$SCRIPT_DIR/backup.sh"
fi

step "Stopping the app (the database keeps running)"
dc stop web worker beat

step "Restoring the database"
dc exec -T db sh -c 'dropdb -U "$POSTGRES_USER" --if-exists --force "$POSTGRES_DB" &&
    createdb -U "$POSTGRES_USER" -O "$POSTGRES_USER" "$POSTGRES_DB"'
dc exec -T db sh -c 'pg_restore -U "$POSTGRES_USER" -d "$POSTGRES_DB" --no-owner --exit-on-error' \
    < "$db_file"

if [ -n "$media_file" ]; then
    step "Restoring media"
    dc run --rm --no-deps -T --entrypoint sh web \
        -c 'find /app/media -mindepth 1 -delete && tar -xzf - -C /app' < "$media_file"
fi

step "Starting the app"
dc up -d
wait_for_health || fail "The app did not come back healthy; check: dc logs web"

step "Restore finished"
