#!/usr/bin/env bash
# Start the Print Quality Validator on http://localhost:8000
# Mock mode (no model needed):  CLEF_BACKEND=mock ./run.sh
set -euo pipefail
cd "$(dirname "$0")"

if ! command -v python3 >/dev/null; then
  echo "python3 not found. Install Python 3.10 or later from https://www.python.org/downloads/" >&2
  exit 1
fi
if [ ! -d .venv ]; then
  echo "First run: creating a Python environment in .venv (about 1 minute)…"
  python3 -m venv .venv
  .venv/bin/pip install -q --upgrade pip
fi
.venv/bin/pip install -q -r requirements.txt

# Start Ollama if it is not already running. Looks for the Ollama app / CLI on PATH,
# then a standalone install at ~/.local/ollama/ollama. Override with OLLAMA_BIN=...
OLLAMA_URL="${OLLAMA_HOST:-http://localhost:11434}"
if [ "${CLEF_BACKEND:-ollama}" != "mock" ] && ! curl -s -m 2 "$OLLAMA_URL/api/version" >/dev/null; then
  OLLAMA_BIN="${OLLAMA_BIN:-$(command -v ollama || echo "$HOME/.local/ollama/ollama")}"
  if [ -x "$OLLAMA_BIN" ]; then
    mkdir -p "$HOME/.local/ollama"
    echo "Starting Ollama ($OLLAMA_BIN serve, log: ~/.local/ollama/serve.log)"
    nohup "$OLLAMA_BIN" serve >> "$HOME/.local/ollama/serve.log" 2>&1 < /dev/null &
    for _ in $(seq 1 20); do curl -s -m 1 "$OLLAMA_URL/api/version" >/dev/null && break; sleep 1; done
  else
    echo "!! Ollama is not running and was not found. Install it (README > Setup) or open the Ollama app."
  fi
fi

echo "Backend: ${CLEF_BACKEND:-ollama} | model: ${CLEF_MODEL:-clef-flash:9b} | open http://localhost:${PORT:-8000}"
echo "Stop with Ctrl+C. The model unloads from memory 2 minutes after the last check."
exec .venv/bin/uvicorn app:app --host 127.0.0.1 --port "${PORT:-8000}"
