#!/usr/bin/env bash
# One entry point for AI Orchestrator: environment, database and CLI.
#
# Usage:
#   ./run.sh                 # same as init (setup + starter config + database)
#   ./run.sh setup           # check uv/python and install into .venv only
#   ./run.sh init            # set up, write a starter config if missing, init the database
#   ./run.sh detect         # detect installed CLIs (JSON or table via -- --json)
#   ./run.sh configure      # add API/CLI resources without storing secrets
#   ./run.sh cli <args...>   # run the CLI, e.g. ./run.sh cli health
#   ./run.sh test            # run the test suite in the venv
#
# Environment:
#   AI_ORCHESTRATOR_CONFIG  config path (default ~/.config/ai-orchestrator/config.toml)
#   PYTHON_BIN              interpreter used to create the venv (default python3)

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
cd "$ROOT"

VENV="$ROOT/.venv"
CONFIG="${AI_ORCHESTRATOR_CONFIG:-$HOME/.config/ai-orchestrator/config.toml}"
PYTHON_BIN="${PYTHON_BIN:-python3}"
MIN_PYTHON="3.12"

log()  { printf '\033[1;34m[ai-orchestrator]\033[0m %s\n' "$*"; }
warn() { printf '\033[1;33m[ai-orchestrator]\033[0m %s\n' "$*" >&2; }
die()  { printf '\033[1;31m[ai-orchestrator]\033[0m %s\n' "$*" >&2; exit 1; }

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
# AI Orchestrator configuration.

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

# Offline starter resource.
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
  warn "offline starter config written to $CONFIG; edit it to add real providers."
}

cli() {
  "$VENV/bin/ai-orchestrator" --config "$CONFIG" "$@"
}

init_db() {
  log "initializing database from $CONFIG"
  cli init
}

# -- dispatch -----------------------------------------------------------------

command="${1:-init}"
case "$command" in
  setup)
    setup
    ;;
  init)
    shift || true
    [ "$#" -eq 0 ] || die "unknown argument(s): $*"
    setup
    ensure_config
    init_db
    ;;
  cli)
    shift
    [ "$#" -gt 0 ] || die "usage: ./run.sh cli <args...>"
    setup
    ensure_config
    cli "$@"
    ;;
  detect)
    shift || true
    setup
    cli detect "$@"
    ;;
  configure)
    shift || true
    setup
    ensure_config
    cli setup "$@"
    ;;
  dashboard)
    shift || true
    setup
    ensure_config
    log "starting dashboard from $CONFIG"
    cli dashboard "$@"
    ;;
  agent)
    shift || true
    setup
    ensure_config
    : "${AI_ORCHESTRATOR_AGENT_TOKEN:?AI_ORCHESTRATOR_AGENT_TOKEN must be set for agent API}"
    log "starting agent API from $CONFIG"
    cli agent "$@"
    ;;
  serve)
    shift || true
    setup
    ensure_config
    log "starting MCP stdio server from $CONFIG"
    cli serve "$@"
    ;;
  test)
    setup
    "$VENV/bin/python" -m pytest -q
    ;;
  *)
    die "unknown command '$command' (try init, setup, detect, configure, cli, dashboard, agent, serve, test)"
    ;;
esac
