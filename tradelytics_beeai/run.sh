#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"

export LLM_PROVIDER="${LLM_PROVIDER:-bedrock}"
export TRADELYTICS_DEMO="${TRADELYTICS_DEMO:-0}"
export BEDROCK_REGION="${BEDROCK_REGION:-${AWS_REGION:-${AWS_DEFAULT_REGION:-us-east-1}}}"
export BEDROCK_MODEL_ID="${BEDROCK_MODEL_ID:-us.amazon.nova-micro-v1:0}"
export ATHENA_ALLOW_WRITES="${ATHENA_ALLOW_WRITES:-1}"
if [[ "$LLM_PROVIDER" == "embedded" && -z "${LLM_MODEL_PATH:-}" ]]; then
    export LLM_MODEL_PATH="models/model.gguf"
fi

exec .venv/bin/python -m streamlit run frontend.py --server.address 127.0.0.1
