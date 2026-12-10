#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

skip_model=0
for arg in "$@"; do
    case "$arg" in
        --skip-model-download) skip_model=1 ;;
        *)
            echo "Unknown argument: $arg" >&2
            exit 1
            ;;
    esac
done

if [[ ! -x .venv/bin/python ]]; then
    if ! command -v python3.12 >/dev/null 2>&1; then
        echo "Install Python 3.12 or create .venv manually." >&2
        exit 1
    fi
    python3.12 -m venv .venv
fi

python=".venv/bin/python"
"$python" -m pip install --upgrade pip
"$python" -m pip install -r requirements.txt --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu

if [[ "$skip_model" -eq 0 && ! -f models/model.gguf ]]; then
    "$python" download_model.py
fi

"$python" -m unittest test_local_tools test_embedded test_bedrock -v
