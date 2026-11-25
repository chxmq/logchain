#!/usr/bin/env bash
# LogChain on a GPU server, without Docker.
#
# Sets up a virtualenv with the hash-pinned dependencies, pulls the two
# models into a locally installed Ollama, builds the UI, and prints the two
# commands that start it.  Everything binds to 127.0.0.1: reach it from your
# laptop with an SSH tunnel, not by exposing the ports.
#
#   ssh -L 5173:127.0.0.1:5173 you@gpu-server      # then open http://localhost:5173

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$SCRIPT_DIR"

say()  { printf '\033[0;34m==>\033[0m %s\n' "$*"; }
ok()   { printf '\033[0;32m ok\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33mwarn:\033[0m %s\n' "$*"; }
fail() { printf '\033[0;31merror:\033[0m %s\n' "$*" >&2; exit 1; }

say "Checking prerequisites"
if command -v nvidia-smi >/dev/null 2>&1; then
  ok "GPU: $(nvidia-smi --query-gpu=name,memory.total --format=csv,noheader | head -1)"
else
  warn "No NVIDIA GPU detected; models will run on CPU"
fi

PYTHON_CMD="$(MIN_PY_MINOR=11 MAX_PY_MINOR=13 bash "$SCRIPT_DIR/scripts/detect-python.sh" || true)"
[ -n "$PYTHON_CMD" ] || fail "Python 3.11-3.13 is required"
ok "Python: $("$PYTHON_CMD" --version)"

command -v node >/dev/null 2>&1 && command -v npm >/dev/null 2>&1 || fail "Node.js 20+ and npm are required (https://nodejs.org/)"
ok "Node: $(node --version)"

# Installing a model server is not something a setup script should do by
# piping a download into a shell.  Install Ollama yourself, from a source you
# have checked: https://ollama.com/download
command -v ollama >/dev/null 2>&1 || fail "Ollama is not installed. Install it from https://ollama.com/download and re-run."
ok "Ollama: $(ollama --version 2>&1 | head -1)"

if ! ollama list >/dev/null 2>&1; then
  say "Starting Ollama on 127.0.0.1:11434"
  OLLAMA_HOST=127.0.0.1:11434 nohup ollama serve >/dev/null 2>&1 &
  for _ in $(seq 1 30); do ollama list >/dev/null 2>&1 && break; sleep 1; done
  ollama list >/dev/null 2>&1 || fail "Ollama did not start"
fi

MODEL="${OLLAMA_MODEL:-llama3.2:3b}"
EMBED="${EMBEDDING_MODEL:-nomic-embed-text}"
for model in "$MODEL" "$EMBED"; do
  if ollama list | awk '{print $1}' | grep -qx -e "$model" -e "$model:latest"; then
    ok "Model present: $model"
  else
    say "Pulling $model"
    ollama pull "$model"
  fi
done

say "Installing Python dependencies (hash-verified)"
[ -d backend/venv ] || "$PYTHON_CMD" -m venv backend/venv
backend/venv/bin/pip install --quiet --upgrade pip
backend/venv/bin/pip install --quiet --require-hashes --no-deps -r backend/requirements.txt
ok "backend/venv ready"

say "Building the UI"
(cd frontend && npm ci --no-audit --no-fund && npm run build)
ok "frontend/dist built"

if [ -z "${MONGO_URI:-}" ]; then
  STORAGE_HINT="STORAGE_BACKEND=memory"
  warn "MONGO_URI is not set: using the in-memory store (analyses and documents are lost on restart)"
else
  STORAGE_HINT="MONGO_URI='<your MONGO_URI>'"
fi

cat <<EOF

Setup complete.  Start LogChain with:

  # terminal 1: API on 127.0.0.1:8010
  cd "$SCRIPT_DIR/backend" && $STORAGE_HINT OLLAMA_HOST=http://127.0.0.1:11434 LOG_JSON=0 \\
    venv/bin/uvicorn main:app --host 127.0.0.1 --port 8010

  # terminal 2: UI on 127.0.0.1:5173 (serves frontend/dist and proxies /api)
  cd "$SCRIPT_DIR/frontend" && npm run preview -- --host 127.0.0.1 --port 5173

From your own machine:   ssh -L 5173:127.0.0.1:5173 <user>@$(hostname)
then open:               http://localhost:5173

This server is shared?  Set API_KEY (openssl rand -hex 32) on terminal 1 so
other users of the machine cannot use your instance through loopback.
EOF
