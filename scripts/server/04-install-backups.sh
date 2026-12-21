#!/usr/bin/env bash
# Install the nightly backup as a systemd timer (03:30 server time, America/Chicago).
# Idempotent: safe to run again.
#
#   sudo bash /opt/rentbook/scripts/server/04-install-backups.sh
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib.sh
source "$SCRIPT_DIR/lib.sh"

[ "$(id -u)" -eq 0 ] || fail "Run this as root: sudo bash $0"

step "Installing rentbook-backup.service and rentbook-backup.timer"
cat > /etc/systemd/system/rentbook-backup.service <<UNIT
[Unit]
Description=Rentbook backup (database and media)
Requires=docker.service
After=docker.service

[Service]
Type=oneshot
Environment=RENTBOOK_DIR=$APP_DIR
ExecStart=/usr/bin/env bash $APP_DIR/scripts/server/backup.sh
Nice=10
IOSchedulingClass=idle
UNIT

cat > /etc/systemd/system/rentbook-backup.timer <<'UNIT'
[Unit]
Description=Nightly Rentbook backup

[Timer]
OnCalendar=*-*-* 03:30:00
RandomizedDelaySec=10m
Persistent=true

[Install]
WantedBy=timers.target
UNIT

systemctl daemon-reload
systemctl enable --now rentbook-backup.timer

step "Done"
systemctl list-timers rentbook-backup.timer --no-pager
echo "Run a backup now with: sudo systemctl start rentbook-backup.service"
echo "See how it went with:  sudo journalctl -u rentbook-backup.service -n 50"
