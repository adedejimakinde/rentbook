#!/usr/bin/env bash
# Back up the database and the uploaded media. Run nightly by the rentbook-backup
# systemd timer (installed by 04-install-backups.sh); run it by hand with:
#
#   sudo bash /opt/rentbook/scripts/server/backup.sh
#
# Writes, in BACKUP_DIR (default /opt/rentbook-backups):
#   db-<stamp>.dump        pg_dump custom format (compressed), checked after writing
#   media-<stamp>.tar.gz   the media folder
# and deletes local backups older than KEEP_DAYS (default 14).
#
# Offsite copy (off by default): set BACKUP_RCLONE_REMOTE in .env to an rclone
# remote and path, for example b2:atglace-backups/rentbook, after `sudo rclone config`.
# Copies there are kept BACKUP_RCLONE_KEEP_DAYS (default 30) days.
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib.sh
source "$SCRIPT_DIR/lib.sh"

BACKUP_DIR="${BACKUP_DIR:-/opt/rentbook-backups}"
KEEP_DAYS="${KEEP_DAYS:-14}"
# Optional label in the file names (restore.sh uses "pre-restore").
TAG="${BACKUP_TAG:+${BACKUP_TAG}-}"
STAMP="$(date +%Y%m%d-%H%M%S)"

umask 077
mkdir -p "$BACKUP_DIR"
chmod 700 "$BACKUP_DIR"

db_file="$BACKUP_DIR/db-${TAG}${STAMP}.dump"
media_file="$BACKUP_DIR/media-${TAG}${STAMP}.tar.gz"
trap 'rm -f "$db_file.partial" "$media_file.partial"' EXIT

step "Dumping the database to $db_file"
dc exec -T db sh -c 'pg_dump -U "$POSTGRES_USER" -d "$POSTGRES_DB" --format=custom --compress=6' \
    > "$db_file.partial"
dc exec -T db pg_restore --list < "$db_file.partial" > /dev/null \
    || fail "The new database dump could not be read back; kept the old backups."
mv "$db_file.partial" "$db_file"

step "Archiving media to $media_file"
dc run --rm --no-deps -T --entrypoint tar web -czf - -C /app media > "$media_file.partial"
tar -tzf "$media_file.partial" > /dev/null || fail "The media archive is unreadable."
mv "$media_file.partial" "$media_file"

ls -lh "$db_file" "$media_file"

step "Removing local backups older than $KEEP_DAYS days"
find "$BACKUP_DIR" -maxdepth 1 -type f \( -name 'db-*.dump' -o -name 'media-*.tar.gz' \) \
    -mtime +"$((KEEP_DAYS - 1))" -print -delete

remote="$(env_get BACKUP_RCLONE_REMOTE)"
if [ -n "${BACKUP_SKIP_OFFSITE:-}" ] || [ -z "$remote" ]; then
    echo "Offsite copy: off (BACKUP_RCLONE_REMOTE is not set)."
else
    step "Copying to $remote"
    command -v rclone >/dev/null || fail "BACKUP_RCLONE_REMOTE is set but rclone is not installed."
    rclone copy "$db_file" "$remote/"
    rclone copy "$media_file" "$remote/"
    remote_keep="$(env_get BACKUP_RCLONE_KEEP_DAYS)"
    rclone delete --min-age "${remote_keep:-30}d" "$remote/"
fi

step "Backup finished"
