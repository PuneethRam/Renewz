#!/usr/bin/env bash
# Run the whole MVP on this machine: Postgres and Redis in Docker, then the API, the worker
# and the web app as local processes. Uses the mock LLM unless .env sets real providers.
#
#   scripts/run_local.sh up       start everything (idempotent), seed the demo org
#   scripts/run_local.sh down     stop the API, worker and web (containers keep their data)
#   scripts/run_local.sh status   show what is running
#   scripts/run_local.sh reset    stop everything and delete the local database and blobs
#
# Ports avoid the usual 3000/8000/5432/6379 so it runs next to other projects. Override with
# RENEWZ_LOCAL_API_PORT, RENEWZ_LOCAL_WEB_PORT, RENEWZ_LOCAL_PG_PORT, RENEWZ_LOCAL_REDIS_PORT.
#
# RENEWZ_LOCAL_NAME runs a second, separate instance next to the default one: its own containers,
# database volume, blobs, logs and Next.js build directory. Give it different ports too, e.g.
#   RENEWZ_LOCAL_NAME=fresh RENEWZ_LOCAL_WEB_PORT=3301 RENEWZ_LOCAL_API_PORT=8301 \
#   RENEWZ_LOCAL_PG_PORT=55434 RENEWZ_LOCAL_REDIS_PORT=56381 RENEWZ_LOCAL_FIXTURE_PORT=8398 \
#   scripts/run_local.sh up
#
# The worker reads the demo's sample repo (PuneethRam/Renewz) from this checkout through
# scripts/github_fixture.py, so demo runs don't use up GitHub's unauthenticated rate limit.
# Other repos are redirected to the real API. RENEWZ_LOCAL_GITHUB=live skips the fixture.
set -euo pipefail

ROOT="$(cd "$(dirname "$0")/.." && pwd)"
cd "$ROOT"

API_PORT="${RENEWZ_LOCAL_API_PORT:-8300}"
WEB_PORT="${RENEWZ_LOCAL_WEB_PORT:-3300}"
PG_PORT="${RENEWZ_LOCAL_PG_PORT:-55433}"
REDIS_PORT="${RENEWZ_LOCAL_REDIS_PORT:-56380}"
FIXTURE_PORT="${RENEWZ_LOCAL_FIXTURE_PORT:-8399}"
LOCAL_GITHUB="${RENEWZ_LOCAL_GITHUB:-fixture}"
NAME="${RENEWZ_LOCAL_NAME:-local}"
[[ "$NAME" =~ ^[a-z0-9-]+$ ]] || { echo "RENEWZ_LOCAL_NAME must be lowercase letters, digits or -" >&2; exit 2; }
PG_CONTAINER="renewz-${NAME}-pg"
REDIS_CONTAINER="renewz-${NAME}-redis"
PG_VOLUME="renewz-${NAME}-pgdata"
STATE="$ROOT/var/$NAME"
if [[ "$NAME" == local ]]; then
  BLOBS="$ROOT/var/blobs"
  NEXT_DIST=.next
else
  BLOBS="$ROOT/var/blobs-$NAME"
  NEXT_DIST=".next-$NAME"
fi
mkdir -p "$STATE"

# Optional, gitignored: provider keys and RENEWZ_LLM_PROVIDERS for a real-provider run.
if [[ -f .env ]]; then
  set -a
  # shellcheck disable=SC1091
  source .env
  set +a
fi

# The script owns the infrastructure settings so they always match the containers above.
export RENEWZ_ENV=local
export RENEWZ_DATABASE_URL="postgresql+psycopg://renewz:renewz@localhost:${PG_PORT}/renewz"
export RENEWZ_REDIS_URL="redis://localhost:${REDIS_PORT}/0"
export RENEWZ_BLOB_BACKEND=local
export RENEWZ_BLOB_LOCAL_DIR="$BLOBS"
export RENEWZ_NEXT_DIST_DIR="$NEXT_DIST"
export RENEWZ_WEB_BASE_URL="http://localhost:${WEB_PORT}"
export RENEWZ_LLM_PROVIDERS="${RENEWZ_LLM_PROVIDERS:-[\"mock\"]}"
export NEXT_PUBLIC_API_URL="http://localhost:${API_PORT}"
if [[ "$LOCAL_GITHUB" == fixture ]]; then
  export RENEWZ_GITHUB_API_URL="http://127.0.0.1:${FIXTURE_PORT}"
fi

PY="$ROOT/.venv/bin"

container_up() {
  local name=$1
  shift
  if docker ps --format '{{.Names}}' | grep -qx "$name"; then
    return
  fi
  if docker ps -a --format '{{.Names}}' | grep -qx "$name"; then
    docker start "$name" >/dev/null
  else
    docker run -d --name "$name" "$@" >/dev/null
  fi
}

start_proc() {
  local name=$1
  shift
  local pidfile="$STATE/$name.pid"
  if [[ -f "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
    echo "$name already running (pid $(cat "$pidfile"))"
    return
  fi
  # setsid gives each service its own process group so `down` also stops its children.
  setsid "$@" >"$STATE/$name.log" 2>&1 </dev/null &
  echo $! >"$pidfile"
  echo "$name started (log: var/$NAME/$name.log)"
}

stop_proc() {
  local pidfile="$STATE/$1.pid"
  if [[ -f "$pidfile" ]]; then
    kill -- "-$(cat "$pidfile")" 2>/dev/null || true
    rm -f "$pidfile"
    echo "$1 stopped"
  fi
}

wait_for() {
  local what=$1 url=$2
  for _ in $(seq 1 60); do
    if curl -fsS -o /dev/null "$url" 2>/dev/null; then
      return
    fi
    sleep 1
  done
  echo "$what did not come up at $url; see var/$NAME/" >&2
  exit 1
}

up() {
  [[ -x "$PY/uvicorn" ]] || { echo "Run: python3 -m venv .venv && .venv/bin/pip install -e '.[dev]'" >&2; exit 1; }
  [[ -d web/node_modules ]] || (cd web && npm ci)

  container_up "$PG_CONTAINER" -e POSTGRES_USER=renewz -e POSTGRES_PASSWORD=renewz -e POSTGRES_DB=renewz \
    -p "127.0.0.1:${PG_PORT}:5432" -v "$PG_VOLUME":/var/lib/postgresql/data postgres:16-alpine
  container_up "$REDIS_CONTAINER" -p "127.0.0.1:${REDIS_PORT}:6379" redis:7-alpine
  for _ in $(seq 1 30); do
    docker exec "$PG_CONTAINER" pg_isready -U renewz -d renewz >/dev/null 2>&1 && break
    sleep 1
  done

  "$PY/alembic" upgrade head
  "$PY/python" scripts/sync_content.py
  "$PY/python" scripts/seed_dev.py

  if [[ "$LOCAL_GITHUB" == fixture ]]; then
    start_proc github-fixture "$PY/python" scripts/github_fixture.py --port "$FIXTURE_PORT" \
      --repo "PuneethRam/Renewz=$ROOT"
  fi
  start_proc api "$PY/uvicorn" renewz_api.main:app --host 127.0.0.1 --port "$API_PORT"
  start_proc worker "$PY/arq" renewz_worker.main.WorkerSettings
  start_proc web bash -c "cd web && exec npx next dev -p $WEB_PORT"
  wait_for API "http://localhost:${API_PORT}/health"
  wait_for web "http://localhost:${WEB_PORT}/login"
  if [[ "$NAME" != local ]]; then
    # next dev adds the instance's build dir to these two tracked files on start; undo that.
    git checkout -- web/tsconfig.json web/next-env.d.ts 2>/dev/null || true
  fi

  echo
  echo "Web:  http://localhost:${WEB_PORT}/login  (sign in as admin@example.com or reviewer@example.com)"
  echo "API:  http://localhost:${API_PORT}/docs"
  echo "LLM providers: ${RENEWZ_LLM_PROVIDERS}"
  echo "GitHub: ${RENEWZ_GITHUB_API_URL:-https://api.github.com}"
}

down() {
  stop_proc web
  stop_proc worker
  stop_proc api
  stop_proc github-fixture
}

status() {
  for name in api worker web github-fixture; do
    local pidfile="$STATE/$name.pid"
    if [[ -f "$pidfile" ]] && kill -0 "$(cat "$pidfile")" 2>/dev/null; then
      echo "$name: running (pid $(cat "$pidfile"))"
    else
      echo "$name: stopped"
    fi
  done
  docker ps --filter "name=renewz-${NAME}-" --format '{{.Names}}: {{.Status}}'
}

reset() {
  down
  docker rm -f "$PG_CONTAINER" "$REDIS_CONTAINER" >/dev/null 2>&1 || true
  docker volume rm "$PG_VOLUME" >/dev/null 2>&1 || true
  rm -rf "$BLOBS"
  [[ "$NAME" == local ]] || rm -rf "$ROOT/web/$NEXT_DIST"
  echo "$NAME database and blobs deleted"
}

case "${1:-up}" in
  up) up ;;
  down) down ;;
  status) status ;;
  reset) reset ;;
  *) echo "usage: $0 [up|down|status|reset]" >&2; exit 2 ;;
esac
