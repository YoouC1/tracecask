# TraceCask

**The single-binary, zero-Docker local studio for LLM & AI agent traces, exact token costs, spend guardrails, and prompt replay — built in Blood `0.0.26`.**

Self-hosting Langfuse requires **7 Docker containers and 16 GiB RAM** minimum. **TraceCask** replaces that entire local stack with **one native binary (<10 MB) using <10 MB RAM** and a single local SQLite file.

## Why TraceCask?
- **10-Second Drop-In Setup:** Point `OPENAI_BASE_URL` or `ANTHROPIC_BASE_URL` at `http://127.0.0.1:4318` — zero SDK instrumentation, works with Claude Code, Cursor, Codex, OpenAI, Anthropic, xAI, Gemini, and Ollama.
- **Exact Decimal Cost Accounting:** Uses Blood's `pkg/decimal` for penny-exact USD tracking across input, output, and cached tokens, with micro-USD integer aggregation in SQLite.
- **Live Spend Kill-Switch:** Set a daily USD cap; TraceCask blocks runaway agent loops locally with HTTP 429 before they drain your API credit, and records the blocked request.
- **100% Local-First Privacy:** Prompts, source code, and tool calls never leave `127.0.0.1`. `Authorization`, `x-api-key`, `Cookie`, and common API-key patterns are redacted before SQLite writes.
- **Embedded Web Studio:** Sleek dark/light dashboard served directly from the binary — zero Node, zero Docker, zero external CDN. Live SSE trace tail, trace inspector, model cost chart, budget control, and copy-paste quick-connect snippets.
- **Side-by-Side Diff & 1-Click Replay:** Diff any two traces (prompt + response hunks with exact decimal cost/latency/token deltas) and replay a request against another model/provider/temperature with linked `parent_trace_id` — still behind the budget kill-switch and redactor.
- **Local Agent Session Importers:** `tracecask import claude-code` and `tracecask import codex` scan `~/.claude/projects` / `~/.codex/sessions` JSONL transcripts, redact secrets, compute exact decimal costs, and import idempotently.
- **Scored Fuzzy Search:** `GET /api/traces?q=...&fuzzy=1` ranks matches across model, provider, session, prompt, response, and tool-call names with matched snippet previews; Web Studio supports `/`, `j`/`k`, `r`, `d`, and `Esc` keyboard navigation.
- **Native OTLP/HTTP Trace Receiver:** `POST /v1/traces` (and `/otlp/v1/traces`) accepts OTLP/HTTP JSON from OpenTelemetry, LangChain, CrewAI, PydanticAI, and OpenAI Agents SDK exporters; extracts GenAI/OpenInference semantic attributes, redacts payloads, computes exact decimal costs, and writes additive span columns to SQLite.
- **Built-in MCP Server:** `tracecask mcp [--db PATH]` speaks MCP JSON-RPC 2.0 over stdio with zero stdout noise, exposing `get_spend_summary`, `search_traces`, `inspect_trace`, `get_slowest_calls`, and `set_budget_cap` to agents.
- **Multi-Step Agent Waterfall Studio:** grouped parent/child span timelines by OTLP trace id or `parent_trace_id` lineage, served by `/api/waterfalls` and a pure inline HTML/CSS/SVG Gantt tab with clickable spans, TTFT markers, model badges, and exact per-span USD costs.

## Run

```sh
# Build the native binary (Blood 0.0.26)
blood build tracecask.main --opt 3 -o ./tracecask

# Start the proxy + embedded Web Studio
./tracecask up --port 4318 --db ~/.tracecask/traces.db --daily-budget-usd 10.00

# Point clients at it
export OPENAI_BASE_URL="http://127.0.0.1:4318/v1"
export ANTHROPIC_BASE_URL="http://127.0.0.1:4318"

# Built-in MCP server over stdio (for Claude Code / Cursor / Codex)
claude mcp add tracecask -- tracecask mcp
./tracecask mcp --db ~/.tracecask/traces.db

# Point an OpenTelemetry exporter at the local OTLP/HTTP receiver
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="http://127.0.0.1:4318/v1/traces"

# Totals from the CLI
./tracecask stats
./tracecask stats --json
./tracecask version
./tracecask --help

# Import local AI coding-agent session logs (idempotent, redacted)
./tracecask import claude-code --path ~/.claude/projects --db ~/.tracecask/traces.db --json
./tracecask import codex --path ~/.codex/sessions --db ~/.tracecask/traces.db --dry-run
```

`up` flags: `--host`, `--port`, `--db`, `--daily-budget-usd`, `--openai-upstream`, `--anthropic-upstream`.
Upstreams can also be overridden with `TRACECASK_OPENAI_UPSTREAM` / `TRACECASK_ANTHROPIC_UPSTREAM` or the per-request `X-TraceCask-Upstream` header (never forwarded upstream).

## Proxy routes

| Route | Upstream |
|---|---|
| `POST /v1/chat/completions` | OpenAI-compatible |
| `POST /v1/responses` | OpenAI-compatible |
| `GET /v1/models` | OpenAI-compatible |
| `POST /v1/messages` | Anthropic |

JSON responses and SSE streams are passed through verbatim. Streaming usage is assembled from the final OpenAI `usage` chunk or Anthropic `message_start`/`message_delta` events; TTFT and total latency are measured from the live stream.

## JSON API (Web Studio backend)

| Method | Path | Description |
|---|---|---|
| GET | `/` | Embedded Web Studio |
| GET | `/api/health` | Liveness payload |
| GET | `/api/traces?limit=&offset=&q=&provider=&model=&source=&fuzzy=1` | Filtered, paginated trace list; `fuzzy=1` ranks with snippets/scores |
| GET | `/api/traces/:id` | Full trace detail |
| GET | `/api/diff?left=<id>&right=<id>` | Prompt/response hunks + exact metric and cost deltas |
| POST | `/api/traces/:id/replay` | Replay with model/temperature/max_tokens/system_prompt/messages/upstream/api_key overrides |
| DELETE | `/api/traces` | Clear all traces |
| DELETE | `/api/traces/:id` | Delete one trace |
| GET | `/api/stats` | Totals, today spend, averages, model/provider breakdowns |
| GET | `/api/budget` | Current guardrail + today's spend |
| POST | `/api/budget` | `{"daily_budget_usd": 10, "budget_enabled": true}` |
| POST | `/api/demo-trace` | Record a local demo trace |
| GET | `/api/events` | SSE live trace feed |
| POST | `/v1/traces`, `/otlp/v1/traces` | OTLP/HTTP JSON trace receiver (returns `{"partialSuccess":{}}`; 400 on malformed JSON) |
| GET | `/api/waterfalls` | Grouped multi-span waterfalls by OTLP trace id or `parent_trace_id` lineage |
| GET | `/api/waterfalls/:trace_key` | Ordered parent/child span tree with offsets, durations, depths, TTFT, tokens, exact cost, redacted payloads |

MCP tools exposed by `tracecask mcp`: `get_spend_summary`, `search_traces`, `inspect_trace`, `get_slowest_calls`, and `set_budget_cap` (`daily_budget_usd: 0` disables the guardrail). All responses are derived from the redacted SQLite store.

## Verification

```sh
blood check
blood test
blood lint
blood build tracecask.main --opt 3 -o ./tracecask
python3 tests/e2e.py
```

`tests/e2e.py` spins up a local mock OpenAI/Anthropic upstream, starts the compiled binary on ephemeral ports, and asserts verbatim JSON + SSE passthrough, exact decimal costs and micro-USD totals, secret redaction in SQLite and API output, the 429 budget kill-switch, the Web Studio HTML, live `/api/events` delivery, binary size, and idle RSS. It also verifies Milestone 2 end to end: replay against the mock upstream with model/prompt overrides and `parent_trace_id` linking, replay blocking with HTTP 429 when the budget is exceeded, exact diff hunks and cost/latency deltas via `/api/diff`, idempotent/redacted/exact-cost imports from `tests/fixtures/` for both `claude-code` and `codex`, and ranked fuzzy search with snippets via `/api/traces?q=...&fuzzy=1`. Set `TRACECASK_BIN` to test a binary at another path.

SQLite schema upgrades are additive and automatic: opening an older database adds the Milestone 2 (`parent_trace_id`, `source`, `external_id`) and Milestone 3 (`otel_trace_id`, `span_id`, `parent_span_id`, `span_name`, `span_kind`, `start_ms`, `end_ms`) columns without touching existing rows.

The E2E suite also verifies Milestone 3: multi-span OTLP/HTTP JSON ingest with GenAI and OpenInference attributes, exact decimal costs, secret redaction in SQLite and API responses, 200 `partialSuccess` and 400 malformed JSON handling, waterfall list/detail hierarchy with accurate depths, offsets, durations and costs, spawning `./tracecask mcp --db <db>` over stdio and exercising all five tools with zero stdout pollution and no secret leaks, and the Waterfall tab plus OTLP/MCP Quick Connect snippets with zero external CDN dependencies.

## Documentation
- [Three-Gate & 100-Point Evaluation](docs/EVALUATION.md)
- [Product & Architecture Specification](docs/SPEC.md)
