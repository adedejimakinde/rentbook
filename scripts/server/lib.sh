# Shared helpers for the server scripts. Sourced, not run.
# shellcheck shell=bash

# Where the app is checked out on the server. Override for local testing.
APP_DIR="${RENTBOOK_DIR:-/opt/rentbook}"
COMPOSE_FILE_NAME=docker-compose.prod.yml

step() { printf '\n==> %s\n' "$*"; }
fail() { printf '\nERROR: %s\n' "$*" >&2; exit 1; }

# docker, through sudo when this user is not (yet) in the docker group.
docker_cmd() {
    if docker info >/dev/null 2>&1; then
        docker "$@"
    else
        sudo docker "$@"
    fi
}

# docker compose for the production stack, run from the app folder.
dc() {
    (cd "$APP_DIR" && docker_cmd compose -f "$COMPOSE_FILE_NAME" "$@")
}

# The value of KEY in the app's .env (last one wins, surrounding quotes removed).
env_get() {
    local key="$1" value
    value="$(grep -E "^${key}=" "$APP_DIR/.env" 2>/dev/null | tail -n 1 | cut -d= -f2-)" || true
    value="${value%\"}"
    value="${value#\"}"
    value="${value%\'}"
    value="${value#\'}"
    printf '%s' "$value"
}

# First host in ALLOWED_HOSTS, used as the Host header for local health checks.
first_allowed_host() {
    local hosts
    hosts="$(env_get ALLOWED_HOSTS)"
    hosts="${hosts%%,*}"
    hosts="${hosts// /}"
    hosts="${hosts#.}"
    printf '%s' "${hosts:-localhost}"
}

# Wait until gunicorn answers /healthz with 200. Returns non-zero after ~90 seconds.
wait_for_health() {
    local host attempt
    host="$(first_allowed_host)"
    for attempt in $(seq 1 30); do
        if curl -fsS --max-time 5 -H "Host: $host" -H "X-Forwarded-Proto: https" \
            http://127.0.0.1:8000/healthz; then
            echo
            return 0
        fi
        echo "  not ready yet (attempt $attempt of 30), waiting..."
        sleep 3
    done
    return 1
}
