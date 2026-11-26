#!/usr/bin/env bash
# LogChain: start everything with Docker.
#
#   ./run.sh          build and start the full stack, wait until it is healthy
#   ./run.sh dev      start only the database and model server (loopback ports)
#                     and print how to run the API and UI on the host
#   ./run.sh down     stop the stack (data volumes are kept)
#   ./run.sh logs     follow the logs

set -euo pipefail

PROJECT_DIR="$(cd "$(dirname "$0")" && pwd)"
cd "$PROJECT_DIR"

say()  { printf '\033[0;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[0;32m ok\033[0m %s\n' "$*"; }
fail() { printf '\033[0;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

command -v docker >/dev/null 2>&1 || fail "Docker is not installed (https://docs.docker.com/get-docker/)"
docker info >/dev/null 2>&1 || fail "Docker is installed but not running"
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is required (docker compose ...)"

random_hex() {
  if command -v openssl >/dev/null 2>&1; then openssl rand -hex 24; else head -c 24 /dev/urandom | od -An -tx1 | tr -d ' \n'; fi
}

ensure_env() {
  if [ ! -f .env ]; then
    say "Creating app/.env from .env.example"
    (umask 077 && cp .env.example .env)
  fi
  # Fill any password still at its placeholder, whether .env was just created
  # here or copied by hand (`cp .env.example .env`, as older docs say).
  if grep -q '__GENERATE__' .env; then
    say "Generating database passwords in app/.env"
    local tmp
    tmp="$(mktemp)"
    sed -e "s/^MONGO_ROOT_PASSWORD=__GENERATE__/MONGO_ROOT_PASSWORD=$(random_hex)/" \
        -e "s/^MONGO_APP_PASSWORD=__GENERATE__/MONGO_APP_PASSWORD=$(random_hex)/" .env > "$tmp"
    cat "$tmp" > .env && rm -f "$tmp"
    chmod 600 .env
    grep -q '__GENERATE__' .env && fail "app/.env still has __GENERATE__ placeholders; replace them (openssl rand -hex 24)"
    ok "app/.env ready (not tracked by git)"
  fi
}

wait_healthy() {
  local service="$1" tries=120 id status
  say "Waiting for $service"
  while [ "$tries" -gt 0 ]; do
    id="$(docker compose ps -q "$service" 2>/dev/null || true)"
    if [ -n "$id" ]; then
      status="$(docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' "$id" 2>/dev/null || true)"
      [ "$status" = "healthy" ] && { ok "$service is healthy"; return 0; }
      [ "$status" = "exited" ] && fail "$service exited; run './run.sh logs'"
    fi
    sleep 3
    tries=$((tries - 1))
  done
  fail "$service did not become healthy; run './run.sh logs'"
}

case "${1:-up}" in
  up)
    ensure_env
    say "Building and starting LogChain (the first run downloads ~2.3 GB of models)"
    docker compose up -d --build
    wait_healthy backend
    wait_healthy frontend
    port="$(grep -E '^APP_PORT=' .env | cut -d= -f2 || true)"
    echo
    ok "LogChain is running at http://localhost:${port:-5173}"
    if grep -qE '^API_KEYS?=.+' .env; then
      echo "   Private mode: the UI will ask for your API key."
    else
      echo "   Public mode: anyone who can reach this port gets an anonymous session."
      echo "   Set API_KEY in app/.env to require a key."
    fi
    ;;
  dev)
    ensure_env
    say "Starting the database and model server on loopback ports"
    docker compose -f docker-compose.yaml -f docker-compose.dev.yaml up -d mongodb mongo-init ollama ollama-init
    wait_healthy mongodb
    wait_healthy ollama
    app_pw="$(grep -E '^MONGO_APP_PASSWORD=' .env | cut -d= -f2)"
    cat <<EOF

Dependencies are up.  Run the API and the UI on the host:

  # terminal 1 (from the repository root; needs https://docs.astral.sh/uv/)
  uv sync
  cd app/backend
  MONGO_URI='mongodb://logchain:${app_pw}@127.0.0.1:27018/log_analysis?authSource=log_analysis' \\
  OLLAMA_HOST=http://127.0.0.1:11435 LOG_JSON=0 \\
    ../../.venv/bin/uvicorn main:app --reload --host 127.0.0.1 --port 8010

  # terminal 2
  cd app/frontend && npm ci && npm run dev      # http://localhost:5173

The models are still downloading if 'docker compose logs ollama-init' is busy.
EOF
    ;;
  down)
    docker compose -f docker-compose.yaml -f docker-compose.dev.yaml down
    ok "Stopped (volumes kept; 'docker compose down -v' deletes the data)"
    ;;
  logs)
    docker compose logs -f --tail=100
    ;;
  *)
    fail "usage: ./run.sh [up|dev|down|logs]"
    ;;
esac
