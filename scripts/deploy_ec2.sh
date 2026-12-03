#!/usr/bin/env bash
# ================================================================
# WorkSphere HR - deploy one commit on the EC2 server.
# Called by GitHub Actions (.github/workflows/ci-cd.yml) over SSH; can also
# be run by hand on the server:
#
#   APP_DIR=~/worksphere bash scripts/deploy_ec2.sh <branch> [commit-sha]
#
# Steps: back up the database -> check out the commit -> rebuild and restart
# -> health check. If the health check fails, the previous commit is rebuilt
# and started again (database changes are not undone: restore the backup
# printed below if needed).
#
# Optional env: COMPOSE_FILES (default "-f docker-compose.ec2.yml"; with HTTPS
# use "-f docker-compose.ec2.yml -f docker-compose.tls.yml").
# ================================================================
set -euo pipefail

BRANCH="${1:?usage: deploy_ec2.sh <branch> [commit-sha]}"
TARGET="${2:-origin/$BRANCH}"
APP_DIR="${APP_DIR:-$HOME/worksphere}"
COMPOSE_FILES="${COMPOSE_FILES:--f docker-compose.ec2.yml}"
BACKUP_DIR="${BACKUP_DIR:-$HOME/backups}"

log() { echo "[deploy $(date +%H:%M:%S)] $*"; }
compose() { docker compose $COMPOSE_FILES "$@"; }
env_value() { grep -E "^$1=" .env | tail -1 | cut -d= -f2- || true; }

cd "$APP_DIR"
[ -f .env ] || { log "ERROR: $APP_DIR/.env is missing"; exit 1; }

PREVIOUS="$(git rev-parse HEAD)"
DB_NAME="$(env_value DB_NAME)"; DB_NAME="${DB_NAME:-worksphere_hr}"
DB_USER="$(env_value DB_USER)"; DB_USER="${DB_USER:-worksphere}"

# 1. Backup
mkdir -p "$BACKUP_DIR"
BACKUP="$BACKUP_DIR/predeploy_$(date +%F_%H%M%S)_${PREVIOUS:0:7}.dump"
if docker ps --format '{{.Names}}' | grep -qx worksphere_postgres; then
    log "Backing up database to $BACKUP"
    docker exec worksphere_postgres pg_dump -U "$DB_USER" -d "$DB_NAME" -Fc > "$BACKUP"
    find "$BACKUP_DIR" -name 'predeploy_*.dump' -mtime +14 -delete
else
    log "Postgres is not running; skipping backup"
fi

# 2. Code (untracked files such as .env are never touched)
log "Fetching $BRANCH"
git fetch --prune origin "$BRANCH"
git checkout -q -B "$BRANCH" "origin/$BRANCH"
git reset -q --hard "$TARGET"
CURRENT="$(git rev-parse HEAD)"
log "Deploying ${CURRENT:0:7} (was ${PREVIOUS:0:7})"

start_stack() {
    compose build
    compose up -d --remove-orphans
    compose restart nginx   # nginx caches the old django IP otherwise (502)
}

healthy() {
    for _ in $(seq 1 30); do
        if docker exec worksphere_django curl -fsS http://localhost:8000/health/ >/dev/null 2>&1; then
            code="$(curl -s -o /dev/null -w '%{http_code}' http://localhost/health/ || true)"
            case "$code" in 200|301|302|308) return 0 ;; esac
        fi
        sleep 5
    done
    return 1
}

# 3. Build and start
start_stack
if healthy; then
    log "OK: ${CURRENT:0:7} is live"
    docker image prune -f >/dev/null || true
    exit 0
fi

# 4. Roll back
log "ERROR: health check failed - recent django logs:"
compose logs --tail=60 django || true
if [ "$CURRENT" != "$PREVIOUS" ]; then
    log "Rolling back to ${PREVIOUS:0:7}"
    git reset -q --hard "$PREVIOUS"
    start_stack
    healthy && log "Rolled back to ${PREVIOUS:0:7}" || log "Rollback is not healthy either - check the server"
fi
log "Database backup from before this deploy: $BACKUP"
exit 1
