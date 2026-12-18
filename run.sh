#!/usr/bin/env bash
# One entry point for AI Orchestrator: environment, database, dashboard
# (frontend + backend API), remote agent API and CLI.
#
# Usage:
#   ./run.sh                 # set up, init, then serve dashboard (+ agent API if a token is set)
#   ./run.sh setup           # check uv/python and install into .venv only
#   ./run.sh init            # set up, write a starter config if missing, init the database
#   ./run.sh dashboard       # serve only the web dashboard
#   ./run.sh agent           # serve only the remote agent API
#   ./run.sh cli <args...>   # run the CLI, e.g. ./run.sh cli smoke --goal "..."
#   ./run.sh test            # run the test suite in the venv
#
# Environment:
#   AI_ORCHESTRATOR_CONFIG       config path (default ~/.config/ai-orchestrator/config.toml)
#   AI_ORCHESTRATOR_WEB_PORT    dashboard port (default 8765)
#   AI_ORCHESTRATOR_AGENT_PORT  agent API port (default 8766)
#   AI_ORCHESTRATOR_AGENT_TOKEN bearer token; the agent API is skipped when unset
#   PYTHON_BIN                 interpreter used to create the venv (default python3)

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VENV="$ROOT/.venv"
CONFIG="${AI_ORCHESTRATOR_CONFIG:-$HOME/.config/ai-orchestrator/config.toml}"
WEB_HOST="${AI_ORCHESTRATOR_WEB_HOST:-127.0.0.1}"
WEB_PORT="${AI_ORCHESTRATOR_WEB_PORT:-8765}"
AGENT_HOST="${AI_ORCHESTRATOR_AGENT_HOST:-127.0.0.1}"
AGENT_PORT="${AI_ORCHESTRATOR_AGENT_PORT:-8766}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
MIN_PYTHON="3.12"

WEB_PID=""
AGENT_PID=""

log()  { printf '\033[1;34m[ai-orchestrator]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[ai-orchestrator] %s\033[0m\n' "$*" >&2; }
die()  { printf '\033[1;31m[ai-orchestrator] %s\033[0m\n' "$*" >&2; exit 1; }

# -- checks -------------------------------------------------------------------

require_uv() {
  command -v uv >/dev/null 2>&1 || die \
    "uv is required but was not found. Install it: https://docs.astral.sh/uv/getting-started/installation/"
}

check_python() {
  command -v "$PYTHON_BIN" >/dev/null 2>&1 || die \
    "$PYTHON_BIN is required (Python >= $MIN_PYTHON). Set PYTHON_BIN to a 3.12+ interpreter."
  "$PYTHON_BIN" - "$MIN_PYTHON" <<'PY' || die "Python >= $MIN_PYTHON is required; $PYTHON_BIN is too old."
import sys
minimum = tuple(int(part) for part in sys.argv[1].split("."))
if sys.version_info[:2] < minimum:
    sys.exit(f"found Python {sys.version.split()[0]}, need >= {sys.argv[1]}")
PY
}

# -- environment --------------------------------------------------------------

setup() {
  require_uv
  check_python
  if [ ! -x "$VENV/bin/python" ]; then
    log "creating virtual environment at $VENV"
    uv venv "$VENV" --python "$PYTHON_BIN"
  fi
  log "installing dependencies into $VENV (uv sync --extra dev)"
  uv sync --extra dev
}

ensure_config() {
  if [ -f "$CONFIG" ]; then
    return
  fi
  log "no config found; writing an offline starter config to $CONFIG"
  mkdir -p "$(dirname "$CONFIG")"
  cat > "$CONFIG" <<'TOML'
# AI Orchestrator configuration. Everything here is also editable from the
# dashboard Settings page (http://127.0.0.1:8765/settings) with hot-reload.

[orchestrator]
db_path = "~/.local/share/ai-orchestrator/orchestrator.db"
artifact_dir = "~/.local/share/ai-orchestrator/artifacts"
adapter_timeout_seconds = 60

[limits]
max_attempts = 3
hard_ceiling = 5
slot_reclaim_seconds = 900

[failure_policy]
cooldown_seconds = [60, 300, 1800]
jitter_max = 0.2
quota_disables_account = true

[routing]
ranking_source = "deterministic"

[features]
system_one_ranker = false
discussion_table = true
web_dashboard = true
browser_resources = false
tunnel = false

[web]
host = "127.0.0.1"
port = 8765

[tunnel]
enabled = false
agent_port = 8766

# Offline starter resource. Open Settings in the dashboard to add a real
# provider (API key env reference, model, base URL) without editing this file.
[[resources]]
id = "fake-api"
type = "llm_api"
adapter = "fake"
enabled = true

[resources.capabilities]
domains = ["general"]
[resources.capabilities.features]
streaming = true

[resources.privacy]
confidentiality = "suitable"

[resources.selection]
strength_tier = 2
cost_tier = "free"

[[provider_instances]]
id = "fake-api:default"
resource_id = "fake-api"
enabled = true

[provider_instances.auth]
method = "none"
secret_refs = []

[provider_instances.limits]
concurrency = 1
TOML
  warn "offline starter config written; open http://127.0.0.1:8765/settings to add real providers."
}

cli() {
  "$VENV/bin/ai-orchestrator" --config "$CONFIG" "$@"
}

init_db() {
  log "initializing database from $CONFIG"
  cli init
}

# -- servers ------------------------------------------------------------------

cleanup() {
  trap - INT TERM EXIT
  for pid in "$WEB_PID" "$AGENT_PID"; do
    if [ -n "$pid" ] && kill -0 "$pid" 2>/dev/null; then
      kill "$pid" 2>/dev/null || true
      wait "$pid" 2>/dev/null || true
    fi
  done
}

start_dashboard() {
  log "dashboard: http://$WEB_HOST:$WEB_PORT/"
  "$VENV/bin/ai-orchestrator" --config "$CONFIG" dashboard \
    --host "$WEB_HOST" --port "$WEB_PORT" &
  WEB_PID=$!
}

start_agent() {
  if [ -z "${AI_ORCHESTRATOR_AGENT_TOKEN:-}" ]; then
    warn "AI_ORCHESTRATOR_AGENT_TOKEN is unset; skipping the remote agent API"
    return
  fi
  log "agent API: http://$AGENT_HOST:$AGENT_PORT/v1/"
  AI_ORCHESTRATOR_AGENT_TOKEN="$AI_ORCHESTRATOR_AGENT_TOKEN" \
    "$VENV/bin/ai-orchestrator" --config "$CONFIG" agent-server \
    --host "$AGENT_HOST" --port "$AGENT_PORT" &
  AGENT_PID=$!
}

start_all() {
  trap cleanup INT TERM EXIT
  start_dashboard
  start_agent
  log "press Ctrl-C to stop"
  wait
}

# -- dispatch -----------------------------------------------------------------

command="${1:-start}"
case "$command" in
  start)
    setup
    ensure_config
    init_db
    start_all
    ;;
  setup)
    setup
    ;;
  init)
    setup
    ensure_config
    init_db
    ;;
  dashboard)
    setup
    ensure_config
    init_db
    trap cleanup INT TERM EXIT
    start_dashboard
    wait
    ;;
  agent)
    setup
    ensure_config
    init_db
    trap cleanup INT TERM EXIT
    start_agent
    wait
    ;;
  cli)
    shift
    [ "$#" -gt 0 ] || die "usage: ./run.sh cli <args...>"
    setup
    ensure_config
    cli "$@"
    ;;
  test)
    setup
    "$VENV/bin/python" -m pytest -q
    ;;
  *)
    die "unknown command '$command' (try start, setup, init, dashboard, agent, cli, test)"
    ;;
esac
