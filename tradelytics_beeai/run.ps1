$ErrorActionPreference = 'Stop'
Set-Location $PSScriptRoot
if (-not $env:LLM_PROVIDER) { $env:LLM_PROVIDER = 'embedded' }
if (-not $env:TRADELYTICS_DEMO) { $env:TRADELYTICS_DEMO = '1' }
if ($env:LLM_PROVIDER -eq 'embedded' -and -not $env:LLM_MODEL_PATH) { $env:LLM_MODEL_PATH = 'models/model.gguf' }
& '.\.venv\Scripts\python.exe' -m streamlit run frontend.py --server.address 127.0.0.1
