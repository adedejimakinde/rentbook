#!/usr/bin/env bash
# Deploy (or update to) the latest main on the server. Safe to run again: each run
# deploys whatever is on main now.
#
#   bash /opt/rentbook/scripts/server/03-deploy.sh
#
# Clones or updates the repository in /opt/rentbook, checks .env, builds the images
# (the Tailwind CSS is built inside the image), runs migrate and collectstatic, starts
# docker-compose.prod.yml and checks /healthz.
#
# Settings: REPO_URL (default the GitHub repository over SSH), BRANCH (default main),
# RENTBOOK_DIR (default /opt/rentbook).
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source-path=SCRIPTDIR source=lib.sh
source "$SCRIPT_DIR/lib.sh"

REPO_URL="${REPO_URL:-git@github.com:adedejimakinde/rentbook.git}"
BRANCH="${BRANCH:-main}"
CADDYFILE_BEFORE=""

update_code() {
    step "Getting the latest $BRANCH"
    if [ ! -d "$APP_DIR/.git" ]; then
        sudo mkdir -p "$APP_DIR"
        sudo chown "$(id -un):$(id -gn)" "$APP_DIR"
        git clone --branch "$BRANCH" "$REPO_URL" "$APP_DIR"
    else
        cd "$APP_DIR"
        if [ -n "$(git status --porcelain --untracked-files=no)" ]; then
            git status --short --untracked-files=no
            fail "Files in $APP_DIR were changed on the server (listed above).
Deploys always use what is on GitHub. Undo them with: cd $APP_DIR && git checkout -- .
(.env is not tracked by git, so it is never touched.)"
        fi
        CADDYFILE_BEFORE="$(git rev-parse -q --verify HEAD:Caddyfile || true)"
        git fetch origin "$BRANCH"
        git checkout -q "$BRANCH"
        git reset -q --hard "origin/$BRANCH"
    fi
    echo "Now at: $(git -C "$APP_DIR" log -1 --format='%h %s (%cr)')"
}

check_env() {
    step "Checking .env"
    if [ ! -f "$APP_DIR/.env" ]; then
        fail "$APP_DIR/.env does not exist.
Create it from the template and fill in every value:
  cp $APP_DIR/.env.production.example $APP_DIR/.env
  nano $APP_DIR/.env
See docs/DEPLOY.md, step 6."
    fi
    chmod 600 "$APP_DIR/.env"
    local placeholders
    placeholders="$(grep -nE '^[A-Z_]+=.*change-me' "$APP_DIR/.env" || true)"
    if [ -n "$placeholders" ]; then
        fail "These .env lines still hold placeholder values:
$placeholders"
    fi
    local key
    for key in SECRET_KEY ADMIN_URL ALLOWED_HOSTS POSTGRES_PASSWORD DATABASE_URL DOMAIN; do
        [ -n "$(env_get "$key")" ] || fail "$key is empty in $APP_DIR/.env."
    done
    [ "$(env_get DEBUG)" = "False" ] || fail "DEBUG must be False in $APP_DIR/.env."
    echo ".env looks complete. DOMAIN=$(env_get DOMAIN)"
}

build_and_start() {
    step "Building images (includes the Tailwind CSS build)"
    dc pull db redis caddy
    dc build --pull

    step "Starting the database and Redis"
    dc up -d --wait db redis

    step "Running database migrations"
    dc run --rm --no-deps web python manage.py migrate --noinput

    step "Collecting static files"
    dc run --rm --no-deps web python manage.py collectstatic --noinput
    dc run --rm --no-deps web test -s staticfiles/css/tailwind.css \
        || fail "The Tailwind CSS is missing from the static files; check the build output."

    step "Starting all services"
    dc up -d --remove-orphans
    # Caddy mounts the Caddyfile as a single file, so it keeps reading the old copy
    # after git replaces it. Restart it when the file changed.
    if [ -n "$CADDYFILE_BEFORE" ] \
        && [ "$CADDYFILE_BEFORE" != "$(git -C "$APP_DIR" rev-parse HEAD:Caddyfile)" ]; then
        echo "Caddyfile changed: restarting Caddy."
        dc restart caddy
    fi
}

check_health() {
    step "Health check"
    if ! wait_for_health; then
        dc ps
        dc logs --tail 50 web
        fail "The site did not pass the health check. The web logs are above."
    fi

    local domain
    domain="$(env_get DOMAIN)"
    domain="${domain%%,*}"
    domain="${domain// /}"
    if [ "$domain" = ":80" ]; then
        if curl -fsS --max-time 5 -o /dev/null -H "Host: $(first_allowed_host)" \
            http://127.0.0.1/healthz; then
            echo "Caddy answers on http://<server IP>/ (IP-only test mode)."
        else
            echo "WARNING: gunicorn is fine but Caddy did not answer on port 80: dc logs caddy"
        fi
    elif curl -fsS --max-time 10 -o /dev/null --resolve "$domain:443:127.0.0.1" \
        "https://$domain/healthz"; then
        echo "Caddy serves https://$domain/ with a valid certificate."
    else
        echo "NOTE: https://$domain/ is not answering yet. If DNS was just pointed at this"
        echo "server, Caddy is still getting the certificate; check with:"
        echo "  docker compose -f $COMPOSE_FILE_NAME logs caddy"
    fi
}

main() {
    update_code
    check_env
    build_and_start
    check_health

    step "Cleaning up old images"
    docker_cmd image prune -f >/dev/null

    step "Deployed"
    dc ps --format 'table {{.Service}}\t{{.Status}}'
}

# Everything runs from main(), which bash has read in full before git updates this file.
main "$@"
exit
