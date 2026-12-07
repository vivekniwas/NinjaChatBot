# Tradelytics Ninja — embedded inference edition

Default execution: Streamlit → Coordinator → native Python agents/tools → embedded llama.cpp GGUF inference. No Ollama, MCP or A2A listener is required. Streamlit still serves the browser on port 8501. The GGUF model is cached once per process and inference is serialized with a lock. The original BeeAI RequirementAgent path is preserved as an optional provider. **The embedded implementation is an application-level reasoning adapter, not a subclass of BeeAI ChatModel**: it bypasses RequirementAgent in embedded mode, uses the existing prompts and Pydantic contracts, schema-constrained final JSON, and a bounded local JSON action loop for XBRL tools. The coordinator already receives the authoritative catalog; the search agent uses the deterministic compiler directly rather than generating unused SQL. All original agent classes, schemas and native tool functions remain.

## Windows PowerShell quick start

Extract into a fresh folder. Python 3.12 is recommended for wheel compatibility; Python 3.13 may require compiling llama-cpp-python with Visual Studio C++ Build Tools and CMake. Do not reuse a broken environment. Install Python 3.12 if needed. In PowerShell:

```powershell
.\setup.ps1
.\run.ps1
```

If script execution is blocked, use `powershell -ExecutionPolicy Bypass -File .\setup.ps1` and similarly for run.ps1 (process-specific policy, not a global change). Setup installs dependencies, downloads the default GGUF model (~4.68 GB), and runs offline tests. To supply your own GGUF, use `setup.ps1 -SkipModelDownload` and set `LLM_MODEL_PATH`. No model weights are included in this archive. Download requires Internet once; inference is local thereafter. Default model source: https://huggingface.co/bartowski/Qwen2.5-7B-Instruct-GGUF (Qwen2.5-7B-Instruct-Q4_K_M.gguf). Check model license and resource needs. 16 GB system RAM is a reasonable starting point, but actual requirements depend on context, runtime and other applications. CPU inference may be slow.

Manual commands (from extracted folder):

```powershell
py -3.12 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt --extra-index-url https://abetlen.github.io/llama-cpp-python/whl/cpu
.\.venv\Scripts\python.exe download_model.py
.\.venv\Scripts\python.exe test_llm.py
$env:TRADELYTICS_DEMO = "1"
$env:LLM_PROVIDER = "embedded"
.\.venv\Scripts\python.exe -m streamlit run frontend.py --server.address 127.0.0.1
```

Open http://localhost:8501. Sample query: `Find semiconductor instruments with Exceptional Fundamental outlook and ROE greater than 20%.` In demo, expected synthetic match is DEMO1 if the model extracts the filters correctly. Demo uses only synthetic rows and a local SQLite registry, never real financial results.

## Environment settings

| Variable | Default | Purpose |
|---|---|---|
| LLM_PROVIDER | embedded | embedded or beeai/ollama |
| LLM_MODEL_PATH | models/model.gguf | Existing local GGUF file |
| LLM_CONTEXT_SIZE | 16384 | Context tokens, includes prompts and output |
| LLM_THREADS | min(8, CPU count) | CPU threads |
| LLM_GPU_LAYERS | 0 | CPU default; -1 offloads all supported layers with a compatible GPU build |
| LLM_MAX_TOKENS | 3072 | Max generated tokens per inference |
| LLM_TIMEOUT_SECONDS | 300 | Cooperative per-inference time limit including lock wait and model loading |
| LLM_MAX_ITERATIONS | 6 | Max XBRL tool decisions before finalization |
| LLM_CHAT_FORMAT | model default | Optional llama-cpp chat template override |
| TRADELYTICS_DEMO | 1 via run.ps1 | Synthetic data; set 0 for production after implementing repository |
| DEMO_REGISTRY_PATH | demo_metric_registry.sqlite3 | Local pending metric definitions |

A timeout is cooperative: it is checked between streamed chunks and after model load, not a hard interruption of native loading/prompt evaluation. An inquiry may contain multiple calls and therefore exceed one inference timeout. Restart the process if a native library hangs. GPU acceleration requires a matching llama-cpp build; merely setting GPU layers does not install one. Reference: https://llama-cpp-python.readthedocs.io/en/latest/.

## Diagnostics

The UI displays agent stage, tool start/finish, inference progress (stream chunk counts), heartbeat and elapsed time, with an expandable structured diagnostic trace. Tool results are opt-in because they may contain sensitive information. Generated partial JSON is not displayed as a user answer; the final validated response is displayed after orchestration. The native backend streams internally. Logs include exceptions; check the terminal for failures. A model can be slow even without localhost HTTP overhead. The default provider does not use network inference. Live tool results are not persisted by the diagnostics component beyond Streamlit session state.

## Optional BeeAI/Ollama fallback

```powershell
.\.venv\Scripts\python.exe -m pip install -r requirements-beeai.txt
$env:LLM_PROVIDER = "beeai"
$env:BEEAI_MODEL = "ollama:YOUR_INSTALLED_MODEL"
.\run.ps1
```

Start Ollama only for this fallback. Original RequirementAgent execution is retained, with a per-reasoning timeout but without the embedded action loop's iteration cap or token progress. Native framework tool events are not all instrumented in fallback mode. To return to embedded, set `$env:LLM_PROVIDER = "embedded"` and restart.

## Optional MCP and A2A adapters

Install `requirements-adapters.txt` only if needed. Run `python mcp_server.py` (port 8001) or `python a2a_server.py` (port 8002) independently, with the desired demo and model configuration. The adapters are not used by the core application. They are loopback-only development interfaces; secure before external deployment. A2A uses the 0.3 SDK. Separate processes do not share the model cache; do not launch these adapters just to use the UI.

## Files

- `embedded_llm.py`: cached local GGUF runtime, streamed inference, lock and cooperative timeout.
- `embedded_chat_model.py`: application reasoning adapter, JSON actions and Pydantic validation.
- `llm.py`: provider selection. `agents.py`: original three application agents and deterministic validation.
- `frontend.py`, `diagnostics.py`: live UI progress and diagnostics.
- `schemas.py`, `tools.py`, `local_tools.py`: original contracts, repository and validated direct tool execution; SQLite connections now closed explicitly.
- `download_model.py`, `setup.ps1`, `run.ps1`: Windows startup and model setup.
- `test_local_tools.py`, `test_embedded.py`: offline unit tests. `test_llm.py`: real inference smoke test.

## Production work remaining
Implement all `AthenaRepository` methods in `tools.py`: real reference catalogs, XBRL taxonomy and facts, a bounded Athena search adapter, and idempotent Iceberg persistence. The query compiler emits SQLite-style positional placeholders and LIMIT/OFFSET; implement an Athena-specific translation and parameter binding (Athena execution parameter literals differ from SQLite binding). Do not execute LLM-generated SQL. Validate all catalog column mappings and units. Use appropriate authentication, TLS, least-privilege IAM, per-agent authorization, tenant isolation, rate limits, audit logging, and protected write endpoints before exposure. Agent cards and servers bind to loopback for local development; they are not secured for public use.

Metric definitions saved in demo are structurally validated only, not financially verified. They remain Pending and are excluded from search until a separate validation, calculation and publication pipeline exists. Formula validation restricts syntax but never evaluates the formula. No real XBRL coverage is asserted. Search pagination is bounded; HasMoreResults is a heuristic when the page is full. The Coordinator validates generated findings against catalogs, but natural language extraction is not guaranteed complete; add semantic regression tests. Multiple ranking predicates may be AND/OR; non-ranking predicates remain AND, sectors within a list use IN. Complex mixed Boolean expressions should be rejected. Session IDs correlate requests; conversational history is not persisted, so each revised inquiry should be self-contained. The LLM cannot directly invoke write or SQL execution tools; the Python orchestration calls these after deterministic checks. The search agent returns the authoritative native tool rows rather than fabricated LLM results.

## Verification

`python -m py_compile *.py` and `python -m unittest test_local_tools test_embedded -v` passed in the build environment (9 tests). The embedded tests mock inference, exercise coordinator-to-native-search, validated XBRL tool observations, forbidden tool rejection, retry and stream aggregation. Actual llama-cpp model execution, grammar compatibility with the selected GGUF, Windows installation, Streamlit UI and optional BeeAI/MCP/A2A integration were not tested here; model weights and native library were unavailable and dependency download from this environment failed. Run `test_llm.py` locally before trying the UI. A model's constrained JSON can still contain incorrect financial reasoning or miss a criterion; review results and add semantic regression tests before production use.
