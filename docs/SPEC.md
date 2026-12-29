# TraceCask — Product & Architecture Specification

**Tagline:** *The 3 MB, zero-Docker local studio for LLM & AI agent traces, exact token costs, spend guardrails, and prompt replay — written in Blood `0.0.26`.*

---

## 1. Product Vision & 10x+ Leap vs. Incumbent

| Dimension | Self-Hosted Langfuse (Incumbent) | **TraceCask (Blood `0.0.26`)** | Leap |
|---|---|---|---|
| **Deployment** | 7 Docker containers (Web, Worker, Postgres, ClickHouse, Redis, MinIO) | **1 single native binary** (`tracecask`) | **0 containers vs. 7** |
| **Idle Memory** | **16 GiB RAM** minimum recommended (official docs) | **< 20 MB RSS** | **~800x less RAM** |
| **Binary / Install** | Multi-GB container images + Compose YAML | **< 5 MB binary**, 1-command install | **> 500x smaller** |
| **Time to First Trace** | 15–45 minutes + SDK instrumentation | **10 seconds** (1 env var, zero SDK edits) | **~100x faster** |
| **Cost Math** | Floating-point approximations | **Exact `decimal` arithmetic** (`pkg/decimal`) | **Zero penny drift** |
| **Privacy / Compliance** | Cloud SaaS or complex cluster ops | **100% localhost SQLite** + secret/PII redactor | **Zero data egress** |
| **AI-Native Loop** | Passive dashboard | **Live Spend Kill-Switch + Replay/Diff + MCP Server** | **Closed-loop control** |

---

## 2. Core Architecture (Blood `0.0.26`)

TraceCask compiles to **one self-contained native executable** (`tracecask`) with an embedded, zero-external-CDN modern Web UI served directly from the binary.

```text
┌─────────────────────────────────────────────────────────────────────────┐
│                    AI Agents & Apps (Zero SDK Edits)                    │
│  Claude Code · Cursor · Codex · OpenAI SDK · Anthropic SDK · Ollama     │
└───────────────────┬─────────────────────────────────┬───────────────────┘
                    │ OPENAI_BASE_URL /               │ OTLP/HTTP or
                    │ ANTHROPIC_BASE_URL              │ JSONL Import
                    ▼                                 ▼
┌─────────────────────────────────────────────────────────────────────────┐
│                     TraceCask Binary (Blood 0.0.26)                     │
│                                                                         │
│  1. Reverse Proxy Engine (pkg/http + pkg/http.tls)                      │
│     - Transparent HTTP/1.1 & SSE streaming passthrough (zero buffering) │
│     - Measures TTFT (Time to First Token), total latency, tokens/sec    │
│     - Provider adapters: OpenAI, Anthropic, xAI, Gemini, Ollama         │
│                                                                         │
│  2. Budget & Guardrail Gate (pkg/decimal + pkg/ratelimit)               │
│     - Exact decimal USD cost calculation from model pricing catalog     │
│     - Per-session / daily / monthly USD & token hard caps (HTTP 429)    │
│     - PII & API-key redaction filter before persistence                 │
│                                                                         │
│  3. Local Storage Engine (pkg/bsqlite)                                  │
│     - Single-file SQLite WAL database (~/.tracecask/traces.db)          │
│     - Full request/response bodies, streaming chunks, tool calls, tags  │
│                                                                         │
│  4. Embedded Web Studio (served on http://127.0.0.1:4318)               │
│     - Real-time SSE live tail of traces & streaming tokens              │
│     - Waterfall & tool-call timeline, exact cost breakdown by model     │
│     - Side-by-side Prompt/Response Diff & 1-Click Replay Playground     │
│                                                                         │
│  5. CLI + Built-in MCP Server (pkg/mcp + pkg/mcp.stdio)                 │
│     - `tracecask up`, `stats`, `tail`, `export`, `import`, `mcp`         │
│     - Agents query their own spend, slow spans, and errors via MCP      │
└─────────────────────────────────────────────────────────────────────────┘
```

---

## 3. UI / UX Design Bar (End-User Polish)

TraceCask is an **end-user studio**, never a raw developer log dumper:
- **Zero-dependency embedded Web UI** (single-file HTML/CSS/JS bundled directly into the Blood binary; works 100% offline with zero CDN calls).
- **Visual Direction:** Crisp dark-first precision instrument aesthetic (inspired by Linear / Raycast / Vercel Telemetry) with light-mode toggle, monospace tabular numerals for latency/tokens/USD, color-coded provider & status badges, and instant keyboard navigation (`/` search, `j`/`k` move, `r` replay, `d` diff).
- **Five Primary Views:**
  1. **Live Traces:** Real-time SSE stream table (timestamp, provider/model, status, TTFT, total latency, input/output/cached tokens, exact USD cost, session/tag).
  2. **Trace Inspector:** Structured message thread (System / User / Assistant / Tool Calls / Tool Results), raw JSON toggle, timing breakdown bar, and redacted-headers view.
  3. **Cost & Budgets:** Daily/session spend charts (inline SVG), model breakdown table, cache hit savings, and interactive daily/session USD cap sliders with instant kill-switch toggle.
  4. **Diff & Replay:** Compare any two traces side-by-side (prompt diff + output diff + cost/latency delta) and replay any request against the same or a different model right from the UI.
  5. **Quick Connect:** Copy-paste 1-line setup cards for Claude Code, Cursor, Codex, OpenAI SDK, Anthropic SDK, xAI, and Ollama — plus a live "Send Test Trace" button.

---

## 4. Milestone 1–4 Roadmap

### Milestone 1 — Working End-to-End Proxy, SQLite Store, Exact Cost Engine & Embedded Web Studio
- **CLI:** `tracecask up [--port 4318] [--db ~/.tracecask/traces.db] [--daily-budget-usd 10.00]`, `tracecask stats`, `tracecask version`.
- **Proxy Engine:** Transparent reverse proxy for OpenAI-compatible (`/v1/chat/completions`, `/v1/responses`, `/v1/models`) and Anthropic (`/v1/messages`) endpoints, supporting both standard JSON and **live SSE streaming passthrough** with TTFT measurement.
- **Exact Cost Engine:** Built on `pkg/decimal` with curated 2026 pricing table (OpenAI GPT-4o/o3/GPT-5, Anthropic Claude Sonnet/Opus/Haiku, xAI Grok, Gemini, Ollama=$0) + user override TOML.
- **Privacy & Guardrails:** Automatic redaction of `Authorization`, `x-api-key`, and common secret patterns before SQLite write; optional daily USD budget cap returning structured `429` JSON when exceeded.
- **SQLite Persistence:** `pkg/bsqlite` WAL-mode schema (`traces`, `budgets`, `pricing_overrides`) with indexed queries and pagination.
- **Embedded Web Studio:** Full dark/light interactive dashboard served at `http://127.0.0.1:4318/` with live trace list, trace detail inspector, cost summary, quick-connect guide, and REST API (`/api/traces`, `/api/traces/:id`, `/api/stats`, `/api/budget`, `/api/health`).
- **Quality Gate:** `blood check`, `blood test`, `blood lint` (0 findings), plus real end-to-end integration test spinning up a local mock upstream LLM server (JSON + SSE streaming), routing requests through `tracecask`, verifying SQLite persistence, exact decimal cost, redaction, budget enforcement, and Web UI API responses.

### Milestone 2 — Replay Playground, Prompt/Response Diff & Claude Code / Codex Log Importer
- Side-by-side trace diff (`pkg/diff`) + 1-click Replay API & UI (re-run any captured prompt against another model/temperature and compare cost/TTFT/output).
- `tracecask import claude-code` & `tracecask import codex` parsers for historical local JSONL sessions.
- Fuzzy full-text search (`pkg/fuzzy`) across prompts, responses, and tool calls.

### Milestone 3 — OTLP/HTTP Ingest, Built-in MCP Server & Multi-Step Agent Waterfall
- Native OTLP/HTTP trace receiver (`pkg/otel`, `pkg/otel.http`) for LangChain, CrewAI, PydanticAI, and OpenAI Agents SDK.
- Built-in MCP server (`tracecask mcp` via `pkg/mcp` + `pkg/mcp.stdio`) exposing tools: `get_spend_summary`, `search_traces`, `inspect_trace`, `get_slowest_calls`, `set_budget_cap`.
- Parent/child span waterfall view for multi-turn agent loops & parallel tool calls.

### Milestone 4 — One-Click Installers, Cross-Platform Releases & Benchmark Suite
- One-click shell installer (`curl -fsSL https://raw.githubusercontent.com/YoouC1/tracecask/main/install.sh | sh`) + PowerShell installer (`install.ps1`) + Homebrew formula + GitHub Releases with `SHA256SUMS`.
- Reproducible benchmark suite comparing TraceCask vs. self-hosted Langfuse Docker Compose on binary/image size, cold-start time, idle RSS, active RSS under 1,000 traces, and p99 proxy overhead.

---

## 5. Benchmark Plan (vs. Self-Hosted Langfuse)

Every release will publish reproducible measurements on the same Linux host:
1. **Footprint:** Single binary size (MB) vs. Langfuse 7-container image size.
2. **Cold Start:** Time from launch to `HTTP 200 /api/health` (ms).
3. **Idle Memory:** RSS after 60s idle (MB) vs. Langfuse Compose RSS.
4. **Proxy Overhead:** Median & p99 added latency (ms) and TTFT delta on local mock SSE stream (100 concurrent requests).
5. **Query Speed:** Time to filter & aggregate 10,000 traces in `bsqlite` (ms).
