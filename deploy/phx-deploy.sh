#!/usr/bin/env bash
# phx-code: wasaly
# phx-name: Wasaly
# phx-dir: /opt/wasaly-api
# phx-health: https://wasaly.phoenixsystems.online/health
# phx-rollback: yes
# phx-compose: /opt/wasaly-api/docker-compose.yml (project wasaly-api, pinned by name: in the file)
# Deploy plugin for Wasaly API, run by phx-deploy (owned by PCC): detaching, locking, renice, retry and cleanup are done by PCC, not here.
# Usage: phx-deploy wasaly            -> deploy origin/master
#        phx-deploy wasaly rollback   -> put the previous API image back (wasaly-api:previous), DB untouched
# Only this project's services are touched; only changed services are recreated. Exits non-zero when not healthy.
set -euo pipefail
START=$(date +%s)
DIR=/opt/wasaly-api
export COMPOSE_PROJECT_NAME=wasaly-api COMPOSE_FILE=docker-compose.yml   # exact project and file; never a dev/root compose file
REPO=sameh0el0sayed/Wasaly-App-Api
BRANCH=master
HEALTH=https://wasaly.phoenixsystems.online/health  # C-20261209-38: new host
HEALTH_OLD=https://phoenixsystems.online/wasaly-api/health  # fallback while the old path is still proxied
TOKEN_FILE=/root/.gh_token
IMAGE=wasaly-api

cd "$DIR"
step() { echo "phx-step: $*"; }   # C-20261203-07: live phase lines for the PCC Deployments page

health() {
  local body code ver
  body=$(mktemp)
  code=$(curl -s -o "$body" -w "%{http_code}" "$HEALTH" || true)
  if [ "$code" != "200" ]; then
    step "WARN health $code on $HEALTH, trying the old path"
    code=$(curl -sL -o "$body" -w "%{http_code}" "$HEALTH_OLD" || true)
  fi
  if [ "$code" = "200" ]; then
    ver=$(python3 -c 'import json,sys;print(json.load(open(sys.argv[1])).get("version",""))' "$body" 2>/dev/null || true)
    step "health OK - deploy done"
    echo "wasaly: OK ${ver:-$(cat VERSION 2>/dev/null)}"
    echo "runtime: $(( $(date +%s) - START ))s"
  else
    step "FAIL health $code"
    echo "wasaly: FAIL $code"
    docker compose logs api --tail=40
    exit 1
  fi
}

if [ "${1:-}" = "rollback" ]; then
  docker image inspect "$IMAGE:previous" >/dev/null 2>&1 || { echo "wasaly: FAIL no $IMAGE:previous image"; exit 1; }
  step "rollback to $IMAGE:previous"
  docker tag "$IMAGE:previous" "$IMAGE:latest"
  docker compose up -d --no-deps --no-build --wait --wait-timeout 180 api
  echo "rollback: $IMAGE:previous is live"
  health
  exit 0
fi

# 1) source: fetch with the token and align the deploy clone to origin/master (this dir is deploy-only; .env, volumes and DB are untouched)
AUTH=$(printf 'x-access-token:%s' "$(cat "$TOKEN_FILE")" | base64 -w0)
git -c "http.https://github.com/.extraheader=AUTHORIZATION: basic $AUTH" fetch --quiet "https://github.com/$REPO.git" "$BRANCH"
git reset --hard FETCH_HEAD >/dev/null
echo "1.6.$(git rev-list --count HEAD)" > VERSION   # same scheme as the workflow (+1 per commit)
echo "source: $(git rev-parse --short HEAD) version $(cat VERSION)"
step "source $(git rev-parse --short HEAD) version $(cat VERSION)"
# C-20261209-03 root fix: PCC may run a stale copy of this plugin (cause of the 2026-12-08 "step: command not found" failure).
# Self-watch: compare the running copy with the repo version. Recovery: re-run the repo version once. Alert: phx-step WARN line in the PCC deploy log.
SELF=$(readlink -f "${BASH_SOURCE[0]}")
if [ -z "${PHX_SELF_SYNCED:-}" ] && [ -f "$DIR/deploy/phx-deploy.sh" ] && ! cmp -s "$SELF" "$DIR/deploy/phx-deploy.sh"; then
  step "WARN plugin copy $SELF differs from the repo - re-running the repo version (refresh the copy)"
  PHX_SELF_SYNCED=1 exec bash "$DIR/deploy/phx-deploy.sh" "$@"
fi

# 2) backup first (keep last 14); any failure stops the deploy
step "backup started"
mkdir -p /opt/wasaly-backups
docker compose exec -T db nice -n 19 pg_dump -U transport -d transport | nice -n 19 gzip > "/opt/wasaly-backups/pre-deploy-$(date +%Y%m%d-%H%M%S).sql.gz"
test -s "$(ls -t /opt/wasaly-backups/*.sql.gz | head -1)"
ls -t /opt/wasaly-backups/*.sql.gz | tail -n +15 | xargs -r rm -f
step "backup done"

# 3) build first (the running API keeps serving); keep the current image as :previous for rollback
docker image inspect "$IMAGE:latest" >/dev/null 2>&1 && docker tag "$IMAGE:latest" "$IMAGE:previous" || true
step "build started"
B0=$(date +%s)
if ! nice -n 19 docker compose build api; then
  docker image inspect "$IMAGE:previous" >/dev/null 2>&1 && docker tag "$IMAGE:previous" "$IMAGE:latest" || true
  step "FAIL build - live version untouched"
  echo "wasaly: FAIL build (running API untouched)"
  exit 1
fi

step "build done ($(( $(date +%s) - B0 ))s)"
# 4) db / redis: recreated only when their compose config changed (no-op otherwise)
docker compose up -d --no-deps --no-build --remove-orphans --wait --wait-timeout 180 db redis

# 5) migrate with the new image BEFORE the new API starts, then recreate only the API
FROM_REV=$(docker compose exec -T api alembic current 2>/dev/null | grep -o "^[0-9a-z_]*" | head -1 || true)
docker compose run --rm --no-deps api alembic upgrade head   # prints "Running upgrade X -> Y" lines for PCC (expand-only migrations)
# C-20261214-11: never start an API whose models need columns the database lacks (old API keeps serving)
docker compose run --rm --no-deps api python scripts/check_migrations.py db || { step "schema check failed - API not switched"; exit 1; }

TO_REV=$(docker compose run --rm --no-deps api alembic heads 2>/dev/null | grep -o "^[0-9a-z_]*" | head -1 || true)
step "migrations: ${FROM_REV:-?} -> ${TO_REV:-?}"
# 5b) zero-downtime switch (C-20261202-02): GREEN serves while the compose API is recreated, then traffic returns to it.
# Needs the host nginx upstream include owned by PCC; without it the old in-place recreate is used.
UPSTREAM=/etc/nginx/phx-upstreams/wasaly.conf
BLUE_PORT=8003
GREEN_PORT=${GREEN_PORT:-8013}
GREEN=wasaly-api-green
# Root fix 2026-12-16: edit the upstream only together with a passing 'nginx -t'; on any failure the file is
# restored at once (it was left pointing at the removed GREEN port, so the next nginx reload by anyone = 502).
switch_to() {
  cp -p "$UPSTREAM" "$UPSTREAM.phxbak"
  sed -i -E "s/127\.0\.0\.1:[0-9]+/127.0.0.1:$1/" "$UPSTREAM"
  if nginx -t >/dev/null 2>&1 && systemctl reload nginx; then rm -f "$UPSTREAM.phxbak"; return 0; fi
  mv -f "$UPSTREAM.phxbak" "$UPSTREAM"; return 1
}
# Self-heal: our own upstream must always point at BLUE when no switch is running.
[ -f "$UPSTREAM" ] && grep -q "127.0.0.1:$GREEN_PORT" "$UPSTREAM" && ! docker ps -q --filter "name=^$GREEN$" | grep -q . && \
  sed -i -E "s/127\.0\.0\.1:[0-9]+/127.0.0.1:$BLUE_PORT/" "$UPSTREAM" && step "upstream repaired: pointed at the removed GREEN port, back to BLUE $BLUE_PORT"
port_ok() { for _ in $(seq 1 24); do [ "$(curl -s -o /dev/null -w '%{http_code}' "http://127.0.0.1:$1/health" || true)" = 200 ] && return 0; sleep 5; done; return 1; }
# Another system's broken nginx file must not block or roll back Wasaly: without a passing 'nginx -t'
# no switch is possible, so the in-place recreate is used (a few seconds of restart instead of a failed deploy).
NGINX_OK=1; nginx -t >/dev/null 2>&1 || NGINX_OK=0
[ "$NGINX_OK" = 1 ] || { step "nginx -t fails (not a Wasaly file) - in-place recreate instead of blue-green"; nginx -t 2>&1 | grep -E "emerg|failed" | head -3 || true; }
if [ -f "$UPSTREAM" ] && [ "$NGINX_OK" = 1 ]; then
  NEED=$(( (384 + 300) * 1024 ))
  for _ in $(seq 1 60); do [ "$(awk '/MemAvailable/{print $2}' /proc/meminfo)" -ge "$NEED" ] && break; sleep 10; done
  [ "$(awk '/MemAvailable/{print $2}' /proc/meminfo)" -ge "$NEED" ] || { step "FAIL memory guard - live version untouched"; echo "wasaly: FAIL memory guard (live API untouched)"; exit 1; }
  step "BLUE (current version) keeps serving while GREEN is prepared"
  docker rm -f "$GREEN" >/dev/null 2>&1 || true
  step "GREEN (new version) starting on 127.0.0.1:$GREEN_PORT"
  docker run -d --name "$GREEN" --network wasaly-api_default --env-file .env -e REDIS_URL=redis://redis:6379/0 -e RUN_BACKGROUND_TASKS=false \
    -v "$DIR/secrets:/srv/secrets:ro" -p "127.0.0.1:$GREEN_PORT:8000" --memory 384m --cpus 0.5 --init --restart unless-stopped \
    --log-driver json-file --log-opt max-size=10m --log-opt max-file=3 "$IMAGE:latest" \
    uvicorn app.main:app --host 0.0.0.0 --port 8000 --workers 1 --timeout-graceful-shutdown 15 >/dev/null
  if ! port_ok "$GREEN_PORT"; then
    docker logs "$GREEN" --tail=40 || true; docker rm -f "$GREEN" >/dev/null 2>&1 || true
    step "FAIL GREEN health - live version untouched"
    echo "wasaly: FAIL green health (live API untouched)"; exit 1
  fi
  step "GREEN healthy - SWITCH traffic to GREEN"
  if ! switch_to "$GREEN_PORT"; then
    docker rm -f "$GREEN" >/dev/null 2>&1 || true
    step "nginx switch refused - upstream restored, in-place recreate instead"
    docker compose up -d --no-deps --no-build --wait --wait-timeout 180 api
  else
  sleep 20   # drain the old API
  if docker compose up -d --no-deps --no-build --wait --wait-timeout 180 api && port_ok "$BLUE_PORT"; then
    step "BLUE replaced by the new version, draining GREEN (20 s)"
    switch_to "$BLUE_PORT"; sleep 20; docker rm -f "$GREEN" >/dev/null
    step "GREEN removed - zero-downtime switch done"
    echo "blue-green: switched with zero downtime"
  else
    step "FAIL new compose API unhealthy - traffic stays on GREEN"
    echo "wasaly: FAIL new compose API unhealthy; traffic stays on $GREEN (port $GREEN_PORT)"; exit 1
  fi
  fi
else
  step "in-place recreate (blue-green not possible now: no $UPSTREAM or nginx -t fails)"
  echo "blue-green: not possible now (no upstream file or nginx -t fails); in-place recreate used"
  docker compose up -d --no-deps --no-build --wait --wait-timeout 180 api
fi
step "translations import"
docker compose exec -T api python -m scripts.import_translations
docker compose ps
docker compose exec -T api alembic current

# 6) health: one line, non-zero exit on failure
health
