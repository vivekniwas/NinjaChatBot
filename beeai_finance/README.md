# Tradelytics Ninja — BeeAI financial research starter

Python 3.12 recommended. Three processes: FastMCP data server, ACP financial agent, FastAPI research agent. Both LLM agents use BeeAI RequirementAgent with Pydantic expected_output. The application also invokes MCP directly for mandatory, auditable reads/writes rather than trusting an LLM to execute them. Original IBM HTTP ACP (not editor ACP) is isolated in two files; it has merged into A2A.

## Quickstart

```bash
python -m venv .venv
source .venv/bin/activate # Windows PowerShell: .venv\Scripts\Activate.ps1
pip install -r requirements.txt
cp .env.example .env # Windows: Copy-Item .env.example .env
ollama pull granite4.1:8b
ollama pull qwen3.5:27b
```
Start Ollama if not already running. In three terminals with the environment activated:

```bash
python mcp_server.py
python acp_server.py
uvicorn app:app --host 127.0.0.1 --port 8000
```

Open http://127.0.0.1:8000/docs or use curl:

```bash
curl -X POST http://127.0.0.1:8000/chat -H 'Content-Type: application/json' -d '{"conversation_id":"demo-1","query_text":"Find stocks with Exceptional fundamental Growth"}'
curl -X POST http://127.0.0.1:8000/chat -H 'Content-Type: application/json' -d '{"conversation_id":"demo-1","query_text":"Semiconductors"}'
curl -X POST http://127.0.0.1:8000/chat -H 'Content-Type: application/json' -d '{"conversation_id":"demo-2","query_text":"Find semiconductor stocks with annual operating cash flow to total debt greater than 50 percent"}'
curl -X POST http://127.0.0.1:8000/chat -H 'Content-Type: application/json' -d '{"conversation_id":"demo-3","query_text":"Analyze DEMOA annual free cash flow margin in percent"}'
```
All demo symbols and numbers are fictional. A model might ask further clarifications. Demo discovery rows persist in discovery.sqlite; conversation state persists in conversation.sqlite. Run `python -m pytest -q` for core tests.

## AWS integration
Set DATA_BACKEND=athena, region, workgroup, output location, IAM credentials through standard AWS credential chain. Create adapter views as specified in sql/contract.sql; the actual Tradelytics table names and columns were not supplied. Athena engine 3 is needed for MERGE. The provided SQL creates the discovery table after you replace its S3 location. The development team must approve and implement metric definitions and expose implemented values/catalog entries through the views. No automatic publication. Enforce serialized/deduplicated writes or a transactional idempotency store in production; MERGE alone does not guarantee uniqueness under concurrency. Catalog uses a single JSON record for simplicity; use normalized registry in production.

## Limitations and production TODO
- Syntax compilation and three deterministic core tests were run; BeeAI/Ollama/MCP/ACP network integration and AWS queries were NOT run. Dependency versions and adapter compatibility must be verified in your environment. No live credentials or actual database schema were supplied.
- Demo retrieves whole universe over MCP and filters deterministically in Python. Push safe sector/known predicates into Athena and batch candidates for production; never paginate before dynamic predicates. Single global AND/OR supported, no nested logic or arbitrary sort (symbol order only).
- Financial engine supports single fact per variable, aligned dates, simple arithmetic. No multi-quarter TTM reconstruction, growth using prior periods, multi-currency/per-share, XBRL dimensions, restatement selection, or complex debt components yet. Proposed definitions are not accounting-validated. Dynamic values must be treated as provisional, especially debt mappings. ETF corporate XBRL is intentionally skipped; ETF holdings aggregation needs its own backend.
- Agent 2 uses sample tag discovery and per-symbol planning. For scale, discover once and implement deterministic issuer-specific tag/period resolution, batch SQL calculations, enforce fact/context selection and token budgets. Missing facts remain indeterminate, not zero. No guarantee narrative is factually faithful just because its JSON is valid.
- Conversation IDs must be authenticated and scoped by user before internet exposure; demo has no auth, no cross-worker locking, no result-set reference support, rate limits or retry policy. Add Redis/DynamoDB conditional versions, JWT, service auth, observability, timeouts, audit records, bounded concurrency and redaction before deployment. Do not expose MCP/ACP publicly.
- Registry checks exact unit/period and aliases; improve canonicalization and pending review lookup. For zero candidates no discovery is executed. Analysis of an existing metric still recalculates for evidence but does not register that metric again.
- Agent 1's final JSON is assembled by Python from tool data; Agent 2 definitions/plans/narrative are structured LLM outputs and its final JSON is assembled by Python. Decimal serializes as JSON strings for precision.

## References
https://i-am-bee.github.io/beeai-framework/modules/agents
https://i-am-bee.github.io/beeai-framework/integrations/mcp.html
https://pypi.org/project/acp-sdk/1.0.3/
https://huggingface.co/Qwen/Qwen3.5-27B
https://ollama.com/library/granite4.1
