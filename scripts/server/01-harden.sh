#!/usr/bin/env bash
# Harden a fresh Ubuntu 24.04 VPS. Idempotent: safe to run again at any time.
#
#   sudo bash scripts/server/01-harden.sh
#
# Updates packages and turns on automatic security updates, sets up the UFW firewall
# (22, 80, 443 only) and fail2ban for SSH, turns off SSH password and root login (only
# if the deploy user has an SSH key), adds a 2 GB swap file and sets the time zone.
# Set DEPLOY_USER to harden for a user other than adedeji.
set -euo pipefail

DEPLOY_USER="${DEPLOY_USER:-adedeji}"
SWAP_FILE=/swapfile
SWAP_SIZE_MB=2048
TIME_ZONE=America/Chicago
SSH_DROPIN=/etc/ssh/sshd_config.d/00-rentbook-hardening.conf

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Run this as root: sudo bash $0"
id "$DEPLOY_USER" >/dev/null 2>&1 || fail "User '$DEPLOY_USER' does not exist."

export DEBIAN_FRONTEND=noninteractive
APT_OPTS=(-y -o Dpkg::Options::=--force-confdef -o Dpkg::Options::=--force-confold)

step "Updating packages"
apt-get update
apt-get "${APT_OPTS[@]}" upgrade
apt-get "${APT_OPTS[@]}" install unattended-upgrades ufw fail2ban python3-systemd

step "Turning on automatic security updates"
cat > /etc/apt/apt.conf.d/20auto-upgrades <<'CONF'
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
APT::Periodic::AutocleanInterval "7";
CONF
systemctl enable --now unattended-upgrades

step "Configuring the UFW firewall (22, 80, 443)"
ufw default deny incoming
ufw default allow outgoing
ufw allow 22/tcp comment 'SSH'
ufw allow 80/tcp comment 'HTTP'
ufw allow 443 comment 'HTTPS and HTTP/3'
ufw --force enable
extra_rules="$(ufw status | awk 'NR>4 && $1 !~ /^(22\/tcp|80\/tcp|443)$/ && NF {print}')"
if [ -n "$extra_rules" ]; then
    printf 'WARNING: UFW has other rules not set by this script; remove them if not needed:\n%s\n' \
        "$extra_rules"
fi

step "Configuring fail2ban for SSH"
cat > /etc/fail2ban/jail.d/sshd.local <<'CONF'
[sshd]
enabled = true
backend = systemd
maxretry = 5
findtime = 10m
bantime = 1h
CONF
systemctl enable fail2ban
systemctl restart fail2ban

step "Hardening SSH"
home_dir="$(getent passwd "$DEPLOY_USER" | cut -d: -f6)"
keys_file="$home_dir/.ssh/authorized_keys"
if ! grep -Eqs '^[^#]*(ssh-(rsa|ed25519|dss)|ecdsa-sha2-|sk-)' "$keys_file"; then
    fail "No SSH key found in $keys_file.
Password and root login were NOT turned off, so you cannot be locked out.
Add your public key first (see docs/DEPLOY.md, step 2), check that you can log in
as $DEPLOY_USER with it, then run this script again."
fi
cat > "$SSH_DROPIN" <<'CONF'
# Written by scripts/server/01-harden.sh. Named 00- so it wins over 50-cloud-init.conf.
PasswordAuthentication no
KbdInteractiveAuthentication no
PermitRootLogin no
PubkeyAuthentication yes
CONF
chmod 644 "$SSH_DROPIN"
sshd -t || fail "The SSH configuration is invalid; nothing was reloaded. Check $SSH_DROPIN."
systemctl reload ssh || systemctl restart ssh

step "Setting up a ${SWAP_SIZE_MB} MB swap file"
if grep -qx "$SWAP_FILE" <<< "$(swapon --show=NAME --noheadings)"; then
    echo "Swap file $SWAP_FILE is already on."
else
    if [ ! -f "$SWAP_FILE" ]; then
        fallocate -l "${SWAP_SIZE_MB}M" "$SWAP_FILE" \
            || dd if=/dev/zero of="$SWAP_FILE" bs=1M count="$SWAP_SIZE_MB" status=none
        chmod 600 "$SWAP_FILE"
        mkswap "$SWAP_FILE"
    fi
    swapon "$SWAP_FILE"
fi
grep -q "^$SWAP_FILE " /etc/fstab || echo "$SWAP_FILE none swap sw 0 0" >> /etc/fstab
echo "vm.swappiness=10" > /etc/sysctl.d/99-rentbook-swap.conf
sysctl -q -p /etc/sysctl.d/99-rentbook-swap.conf

step "Setting the time zone to $TIME_ZONE"
timedatectl set-timezone "$TIME_ZONE"

step "Done"
ufw status verbose | sed -n '1,4p'
swapon --show
echo "Time zone: $(timedatectl show -p Timezone --value)"
echo "SSH: password and root login are off. Keep this window open and test a new"
echo "SSH login as $DEPLOY_USER in a second window before you close it."
