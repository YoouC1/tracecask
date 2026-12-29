# TraceCask

**The single-binary, zero-Docker local studio for LLM & AI agent traces, exact token costs, spend guardrails, and prompt replay — built in Blood `0.0.26`.**

Self-hosting Langfuse requires **7 Docker containers and 16 GiB RAM** minimum. **TraceCask** replaces that entire local stack with **one native binary (<10 MB) using <10 MB RAM** and a single local SQLite file.

## Why TraceCask?
- **10-Second Drop-In Setup:** Point `OPENAI_BASE_URL` or `ANTHROPIC_BASE_URL` at `http://127.0.0.1:4318` — zero SDK instrumentation, works with Claude Code, Cursor, Codex, OpenAI, Anthropic, xAI, Gemini, and Ollama.
- **Exact Decimal Cost Accounting:** Uses Blood's `pkg/decimal` for penny-exact USD tracking across input, output, and cached tokens, with micro-USD integer aggregation in SQLite.
- **Live Spend Kill-Switch:** Set a daily USD cap; TraceCask blocks runaway agent loops locally with HTTP 429 before they drain your API credit, and records the blocked request.
- **100% Local-First Privacy:** Prompts, source code, and tool calls never leave `127.0.0.1`. `Authorization`, `x-api-key`, `Cookie`, and common API-key patterns are redacted before SQLite writes.
- **Embedded Web Studio:** Sleek dark/light dashboard served directly from the binary — zero Node, zero Docker, zero external CDN. Live SSE trace tail, trace inspector, model cost chart, budget control, and copy-paste quick-connect snippets.

## Run

```sh
# Build the native binary (Blood 0.0.26)
blood build tracecask.main --opt 3 -o ./tracecask

# Start the proxy + embedded Web Studio
./tracecask up --port 4318 --db ~/.tracecask/traces.db --daily-budget-usd 10.00

# Point clients at it
export OPENAI_BASE_URL="http://127.0.0.1:4318/v1"
export ANTHROPIC_BASE_URL="http://127.0.0.1:4318"

# Totals from the CLI
./tracecask stats
./tracecask stats --json
./tracecask version
./tracecask --help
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
| GET | `/api/traces?limit=&offset=&q=&provider=&model=` | Filtered, paginated trace list |
| GET | `/api/traces/:id` | Full trace detail |
| DELETE | `/api/traces` | Clear all traces |
| DELETE | `/api/traces/:id` | Delete one trace |
| GET | `/api/stats` | Totals, today spend, averages, model/provider breakdowns |
| GET | `/api/budget` | Current guardrail + today's spend |
| POST | `/api/budget` | `{"daily_budget_usd": 10, "budget_enabled": true}` |
| POST | `/api/demo-trace` | Record a local demo trace |
| GET | `/api/events` | SSE live trace feed |

## Verification

```sh
blood check
blood test
blood lint
blood build tracecask.main --opt 3 -o ./tracecask
python3 tests/e2e.py
```

`tests/e2e.py` spins up a local mock OpenAI/Anthropic upstream, starts the compiled binary on ephemeral ports, and asserts verbatim JSON + SSE passthrough, exact decimal costs and micro-USD totals, secret redaction in SQLite and API output, the 429 budget kill-switch, the Web Studio HTML, live `/api/events` delivery, binary size, and idle RSS. Set `TRACECASK_BIN` to test a binary at another path.

## Documentation
- [Three-Gate & 100-Point Evaluation](docs/EVALUATION.md)
- [Product & Architecture Specification](docs/SPEC.md)
