#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

export LLM_PROVIDER="${LLM_PROVIDER:-embedded}"
export TRADELYTICS_DEMO="${TRADELYTICS_DEMO:-1}"
if [[ "$LLM_PROVIDER" == "embedded" && -z "${LLM_MODEL_PATH:-}" ]]; then
    export LLM_MODEL_PATH="models/model.gguf"
fi

exec .venv/bin/python -m streamlit run frontend.py --server.address 127.0.0.1
