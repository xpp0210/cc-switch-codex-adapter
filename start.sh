#!/usr/bin/env bash
# CC-Switch Codex Adapter — Start adapters

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
LOG_DIR="$SCRIPT_DIR/logs"
mkdir -p "$LOG_DIR"

# ── adapter definitions ──────────────────────────────────────────────
declare -A PORTS URLS MODELS
PORTS=([minimax]=18661 [deepseek]=18662 [glm]=18663)
URLS=([minimax]="https://api.minimaxi.com/v1" [deepseek]="https://api.deepseek.com" [glm]="https://open.bigmodel.cn/api/coding/paas/v4")
MODELS=([minimax]="MiniMax-M2.7" [deepseek]="deepseek-v4-flash" [glm]="glm-5.1")

ADAPTERS="minimax deepseek glm"

# ── alias mapping ────────────────────────────────────────────────────
declare -A ALIAS
ALIAS=([mm]=minimax [minimax]=minimax [ds]=deepseek [deepseek]=deepseek [glm]=glm)

# ── python binary (pythonw on Windows, python3 on Linux) ─────────────
if [[ "$OSTYPE" == "msys" || "$OSTYPE" == "win32" ]]; then
    PYTHON=pythonw
else
    PYTHON=python3
fi

# ── parse arguments ──────────────────────────────────────────────────
START_LIST=()
HAS_UNKNOWN=

if [[ $# -eq 0 || "$1" == "all" ]]; then
    START_LIST=($ADAPTERS)
else
    for arg in "$@"; do
        resolved="${ALIAS[$arg]}"
        if [[ -n "$resolved" ]]; then
            START_LIST+=("$resolved")
        else
            echo "  Warning: unknown adapter '$arg' (skipped)"
            HAS_UNKNOWN=1
        fi
    done
fi

# ── start selected adapters ──────────────────────────────────────────
echo "Starting CC-Switch Codex Adapters..."
echo

for name in "${START_LIST[@]}"; do
    port="${PORTS[$name]}"
    url="${URLS[$name]}"
    model="${MODELS[$name]}"
    echo "  $name  : port $port  model: $model"
    "$PYTHON" "$SCRIPT_DIR/adapter.py" \
        --port "$port" \
        --upstream "$url" \
        --model "$model" \
        --log-file "$LOG_DIR/adapter_${port}.log" &
done

sleep 2
echo
echo "All selected adapters started in background."
echo "  Logs: $LOG_DIR/"
for name in "${START_LIST[@]}"; do
    port="${PORTS[$name]}"
    echo "  Health: http://127.0.0.1:$port/health"
done

if [[ -n "$HAS_UNKNOWN" ]]; then
    echo
    echo "  Available adapters: minimax (mm), deepseek (ds), glm, all"
fi
