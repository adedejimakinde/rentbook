#!/usr/bin/env bash
# Install Docker Engine and the Compose plugin from Docker's official apt repository.
# Idempotent: safe to run again.
#
#   sudo bash scripts/server/02-install-docker.sh
#
# Adds the deploy user (DEPLOY_USER, default adedeji) to the docker group; log out
# and back in afterwards for that to take effect.
set -euo pipefail

DEPLOY_USER="${DEPLOY_USER:-adedeji}"

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "Run this as root: sudo bash $0"
id "$DEPLOY_USER" >/dev/null 2>&1 || fail "User '$DEPLOY_USER' does not exist."

export DEBIAN_FRONTEND=noninteractive

step "Removing distribution Docker packages that conflict with Docker's own"
for pkg in docker.io docker-doc docker-compose docker-compose-v2 podman-docker containerd runc; do
    if dpkg -s "$pkg" >/dev/null 2>&1; then
        apt-get -y remove "$pkg"
    fi
done

step "Adding Docker's apt repository"
apt-get update
apt-get -y install ca-certificates curl
install -m 0755 -d /etc/apt/keyrings
curl -fsSL https://download.docker.com/linux/ubuntu/gpg -o /etc/apt/keyrings/docker.asc
chmod a+r /etc/apt/keyrings/docker.asc
# shellcheck source=/dev/null
codename="$(. /etc/os-release && echo "${UBUNTU_CODENAME:-$VERSION_CODENAME}")"
echo "deb [arch=$(dpkg --print-architecture) signed-by=/etc/apt/keyrings/docker.asc] https://download.docker.com/linux/ubuntu $codename stable" \
    > /etc/apt/sources.list.d/docker.list
apt-get update

step "Installing Docker Engine and the Compose plugin"
apt-get -y install docker-ce docker-ce-cli containerd.io docker-buildx-plugin docker-compose-plugin

step "Setting default log rotation for containers"
if [ ! -f /etc/docker/daemon.json ]; then
    cat > /etc/docker/daemon.json <<'CONF'
{
  "log-driver": "json-file",
  "log-opts": { "max-size": "10m", "max-file": "3" }
}
CONF
    systemctl restart docker
else
    echo "/etc/docker/daemon.json already exists; left as is."
fi
systemctl enable --now docker

step "Adding $DEPLOY_USER to the docker group"
usermod -aG docker "$DEPLOY_USER"

step "Done"
docker --version
docker compose version
echo "Log out and back in (exit, then ssh again) so $DEPLOY_USER can run docker without sudo."
