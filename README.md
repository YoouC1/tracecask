# TraceCask

**The single-binary, zero-Docker local studio for LLM & AI agent traces, exact token costs, spend guardrails, and prompt replay — built in Blood `0.0.27`.**

Self-hosting Langfuse requires **7 Docker containers and 16 GiB RAM** minimum. **TraceCask** replaces that entire local stack with **one native binary (<8 MB) using ~6 MB RAM idle** and a single local SQLite file.

## Install

```sh
# Linux / macOS (one line)
curl -fsSL https://raw.githubusercontent.com/YoouC1/tracecask/main/install.sh | sh

# Windows PowerShell
irm https://raw.githubusercontent.com/YoouC1/tracecask/main/install.ps1 | iex

# Homebrew (formula in Formula/tracecask.rb)
brew install --formula ./Formula/tracecask.rb

# From source (Blood 0.0.27)
blood build tracecask.main --opt 3 -o ./tracecask
```

**Platform note:** upstream HTTPS uses Blood's `tls.openssl` backend (OpenSSL 3), which is Linux-only today, so the published `v0.4.0` binary targets Linux x86_64 and dynamically links the system `libssl.so.3` / `libcrypto.so.3` (preinstalled on mainstream distributions). Building from source needs `libssl-dev` (Debian/Ubuntu) or the equivalent OpenSSL 3 development package. The macOS and Windows installer paths above are prepared for later releases and have no `v0.4.0` assets yet.

The shell installer detects OS/architecture, downloads the release archive, verifies its SHA-256 checksum from `SHA256SUMS.txt`, installs to `~/.local/bin` (override with `TRACECASK_INSTALL_DIR`), and runs `tracecask version`. Point `TRACECASK_RELEASE_BASE_URL` at any directory hosting the release assets to install offline or from a mirror.

## Quick Start

```sh
# Start the proxy + embedded Web Studio on http://127.0.0.1:4318
tracecask up --port 4318 --db ~/.tracecask/traces.db --daily-budget-usd 10.00

# Point clients at it
export OPENAI_BASE_URL="http://127.0.0.1:4318/v1"
export ANTHROPIC_BASE_URL="http://127.0.0.1:4318"

# Live terminal tail (follows new traces as they arrive)
tracecask tail --count 5
tracecask tail --db ~/.tracecask/traces.db --count 1

# Export redacted traces with exact decimal costs
tracecask export --format jsonl --provider openai --limit 50
tracecask export --format csv --model claude-sonnet-4-5 --out traces.csv

# Totals from the CLI
tracecask stats
tracecask stats --json
tracecask version
tracecask --help
```

## Measured Benchmarks

Measured on this Linux host with the compiled binary via [`benchmarks/bench.py`](benchmarks/bench.py) — full methodology and environment metadata in [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md):

| Metric | TraceCask (measured) | Self-hosted Langfuse (documented requirements) |
|---|---:|---|
| Deployment | 1 binary, 0 containers | 7 Docker containers |
| Binary / install size | **7.49 MB** | Multi-GB container images |
| Cold start to HTTP 200 `/api/health` | **2.67 ms** median (4.56 ms p95) | Container stack startup |
| Idle RSS | **6.28 MB** | 16 GiB RAM minimum |
| Active RSS at 1,000 traces | **21.89 MB** | 16 GiB RAM minimum |
| Proxy added latency (median / p99) | **46.73 ms / 54.12 ms** | — |
| SSE TTFT added latency (median / p99) | **1.81 ms / 28.13 ms** | — |
| `/api/stats` at 10,000 traces (p50 / p95) | **11.15 ms / 16.15 ms** | — |
| Filtered `/api/traces` at 10,000 traces (p50 / p95) | **6.62 ms / 7.14 ms** | — |
| Fuzzy search at 10,000 traces (p50 / p95) | **9.25 ms / 9.53 ms** | — |

Langfuse figures are documented vendor minimums (7 containers, 16 GiB RAM minimum), not re-measured here. Reproduce TraceCask's numbers with `python3 benchmarks/bench.py`.

## Why TraceCask?

- **10-Second Drop-In Setup:** Point `OPENAI_BASE_URL` or `ANTHROPIC_BASE_URL` at `http://127.0.0.1:4318` — zero SDK instrumentation, works with Claude Code, Cursor, Codex, OpenAI, Anthropic, xAI, Gemini, and Ollama.
- **Exact Decimal Cost Accounting:** Uses Blood's `pkg/decimal` for penny-exact USD tracking across input, output, and cached tokens, with micro-USD integer aggregation in SQLite.
- **Live Spend Kill-Switch:** Set a daily USD cap; TraceCask blocks runaway agent loops locally with HTTP 429 before they drain your API credit, and records the blocked request.
- **100% Local-First Privacy:** Prompts, source code, and tool calls never leave `127.0.0.1`. `Authorization`, `x-api-key`, `Cookie`, and common API-key patterns are redacted before SQLite writes and preserved as redacted in every export.
- **Embedded Web Studio:** Sleek dark/light dashboard served directly from the binary — zero Node, zero Docker, zero external CDN. Live SSE trace tail, trace inspector, model cost chart, budget control, and copy-paste quick-connect snippets.
- **CLI Export & Live Tail:** `tracecask export` writes JSONL or RFC 4180 CSV with exact decimal USD costs; `tracecask tail` follows live traces from the HTTP API or directly from SQLite with `--count N` for scripts.
- **Side-by-Side Diff & 1-Click Replay:** Diff any two traces (prompt + response hunks with exact decimal cost/latency/token deltas) and replay a request against another model/provider/temperature with linked `parent_trace_id` — still behind the budget kill-switch and redactor.
- **Local Agent Session Importers:** `tracecask import claude-code` and `tracecask import codex` scan `~/.claude/projects` / `~/.codex/sessions` JSONL transcripts, redact secrets, compute exact decimal costs, and import idempotently.
- **Scored Fuzzy Search:** `GET /api/traces?q=...&fuzzy=1` ranks matches across model, provider, session, prompt, response, and tool-call names with matched snippet previews; Web Studio supports `/`, `j`/`k`, `r`, `d`, and `Esc` keyboard navigation.
- **Native OTLP/HTTP Trace Receiver:** `POST /v1/traces` (and `/otlp/v1/traces`) accepts OTLP/HTTP JSON from OpenTelemetry, LangChain, CrewAI, PydanticAI, and OpenAI Agents SDK exporters; extracts GenAI/OpenInference semantic attributes, redacts payloads, computes exact decimal costs, and writes additive span columns to SQLite.
- **Built-in MCP Server:** `tracecask mcp [--db PATH]` speaks MCP JSON-RPC 2.0 over stdio with zero stdout noise, exposing `get_spend_summary`, `search_traces`, `inspect_trace`, `get_slowest_calls`, and `set_budget_cap` to agents.
- **Multi-Step Agent Waterfall Studio:** grouped parent/child span timelines by OTLP trace id or `parent_trace_id` lineage, served by `/api/waterfalls` and a pure inline HTML/CSS/SVG Gantt tab with clickable spans, TTFT markers, model badges, and exact per-span USD costs.

## CLI Reference

| Command | Description |
|---|---|
| `tracecask up [--host ADDR] [--port PORT] [--db PATH] [--daily-budget-usd AMOUNT] [--openai-upstream URL] [--anthropic-upstream URL]` | Start the reverse proxy, OTLP receiver, and Web Studio |
| `tracecask stats [--db PATH] [--json]` | Spend, token, latency, and model/provider totals |
| `tracecask tail [--url URL] [--db PATH] [--count N]` | Follow new traces as compact lines (timestamp, provider/model, status, TTFT, latency, tokens, exact USD cost). Uses the HTTP API by default (`--url http://127.0.0.1:4318`) or polls SQLite with `--db`. `--count N` exits after N traces. |
| `tracecask export [--db PATH] [--format jsonl\|csv] [--provider P] [--model M] [--source S] [--limit N] [--out FILE]` | Export redacted traces with exact decimal costs. JSONL writes one trace object per line; CSV writes an RFC 4180 header and rows with quoted escaping. Defaults: `--format jsonl`, `--limit 1000`, stdout. |
| `tracecask import claude-code\|codex [--path DIR] [--db PATH] [--dry-run] [--json]` | Import local agent JSONL sessions idempotently |
| `tracecask mcp [--db PATH]` | Built-in MCP server over stdio |
| `tracecask version`, `tracecask --help` | Version and usage |

`up` flags also read `TRACECASK_OPENAI_UPSTREAM` / `TRACECASK_ANTHROPIC_UPSTREAM`, or a per-request `X-TraceCask-Upstream` header (never forwarded upstream).

## Quick Connect

Replace `http://127.0.0.1:4318` with your `--host`/`--port` if customized. All snippets are also available in Web Studio's **Quick Connect** tab with live copy buttons.

### Claude Code

```sh
export ANTHROPIC_BASE_URL="http://127.0.0.1:4318"
export ANTHROPIC_API_KEY="sk-ant-your-key"
claude
```

### Cursor

Set in Cursor → Settings → Models:

```text
OpenAI Base URL: http://127.0.0.1:4318/v1
API Key:         your-openai-key (stored locally)
```

### Codex

```sh
export OPENAI_BASE_URL="http://127.0.0.1:4318/v1"
export OPENAI_API_KEY="sk-your-key"
codex
```

### OpenAI SDK

```python
from openai import OpenAI

client = OpenAI(base_url="http://127.0.0.1:4318/v1", api_key="sk-your-key")
client.chat.completions.create(
    model="gpt-4o-mini",
    messages=[{"role": "user", "content": "hello"}],
)
```

### Anthropic SDK

```python
from anthropic import Anthropic

client = Anthropic(base_url="http://127.0.0.1:4318", api_key="sk-ant-your-key")
client.messages.create(
    model="claude-sonnet-4-5",
    max_tokens=256,
    messages=[{"role": "user", "content": "hello"}],
)
```

### xAI and Gemini (OpenAI-compatible)

```sh
export OPENAI_BASE_URL="http://127.0.0.1:4318/v1"
export OPENAI_API_KEY="xai-your-key"   # or your Gemini key
curl http://127.0.0.1:4318/v1/chat/completions \
  -H "Authorization: Bearer $OPENAI_API_KEY" -H "Content-Type: application/json" \
  -d '{"model":"grok-4","messages":[{"role":"user","content":"hi"}]}'
```

### Ollama (local, $0)

```sh
tracecask up --openai-upstream http://127.0.0.1:11434
export OPENAI_BASE_URL="http://127.0.0.1:4318/v1"
export OPENAI_API_KEY="ollama"
curl http://127.0.0.1:4318/v1/chat/completions \
  -H "Content-Type: application/json" \
  -d '{"model":"ollama/llama3.3","messages":[{"role":"user","content":"hi"}]}'
```

### OTLP / OpenTelemetry

```sh
export OTEL_EXPORTER_OTLP_TRACES_ENDPOINT="http://127.0.0.1:4318/v1/traces"
# alias: http://127.0.0.1:4318/otlp/v1/traces
curl -X POST http://127.0.0.1:4318/v1/traces \
  -H "Content-Type: application/json" \
  -d @otlp-trace.json
```

### MCP Server (Claude Code / Cursor / Codex)

```sh
claude mcp add tracecask -- tracecask mcp
# custom database:
claude mcp add tracecask -- tracecask mcp --db ~/.tracecask/traces.db
```

## Proxy Routes

| Route | Upstream |
|---|---|
| `POST /v1/chat/completions` | OpenAI-compatible |
| `POST /v1/responses` | OpenAI-compatible |
| `GET /v1/models` | OpenAI-compatible |
| `POST /v1/messages` | Anthropic |

JSON responses and SSE streams are passed through verbatim. Streaming usage is assembled from the final OpenAI `usage` chunk or Anthropic `message_start`/`message_delta` events; TTFT and total latency are measured from the live stream.

## HTTP API (Web Studio Backend)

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
python3 benchmarks/bench.py
sh scripts/package-release.sh
```

`tests/e2e.py` spins up a local mock OpenAI/Anthropic upstream and the compiled binary on ephemeral ports. It asserts Milestone 1–4 end to end: verbatim JSON + SSE passthrough, exact decimal costs and micro-USD totals, secret redaction in SQLite and API output, the 429 budget kill-switch, the Web Studio HTML, live `/api/events` delivery, replay/diff/importers/fuzzy search, OTLP multi-span ingest, waterfall hierarchy and costs, all five MCP tools over stdio, redacted JSONL/CSV export with exact costs and filters, live `tail --db` and `tail --url` with `--count`, `scripts/package-release.sh` tarball + `SHA256SUMS.txt`, and `install.sh` SHA-256 verification (including rejecting tampered checksums) against a local HTTP server. Set `TRACECASK_BIN` to test a binary at another path.

SQLite schema upgrades are additive and automatic: opening an older database adds the Milestone 2 (`parent_trace_id`, `source`, `external_id`) and Milestone 3 (`otel_trace_id`, `span_id`, `parent_span_id`, `span_name`, `span_kind`, `start_ms`, `end_ms`) columns without touching existing rows.

## Release Packaging

- `scripts/package-release.sh` builds with `--opt 3`, writes `dist/tracecask-<version>-linux-x86_64.tar.gz` and `dist/SHA256SUMS.txt`, and verifies the checksum.
- `install.sh` / `install.ps1` install verified release binaries on Linux, macOS, and Windows.
- `Formula/tracecask.rb` is the Homebrew formula template.
- `.github/workflows/ci.yml` and `.github/workflows/release.yml` run the full gate suite on Blood `0.0.27` and publish tagged releases with `SHA256SUMS.txt`.

## Documentation

- [Measured Benchmarks & Methodology](docs/BENCHMARKS.md)
- [Three-Gate & 100-Point Evaluation](docs/EVALUATION.md)
- [Product & Architecture Specification](docs/SPEC.md)
