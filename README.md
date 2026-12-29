# TraceCask

**The single-binary, zero-Docker local studio for LLM & AI agent traces, exact token costs, spend guardrails, and prompt replay — built in Blood `0.0.26`.**

Self-hosting Langfuse requires **7 Docker containers and 16 GiB RAM** minimum. **TraceCask** replaces that entire local stack with **one <5 MB native binary using <20 MB RAM** and a single local SQLite file.

## Why TraceCask?
- **10-Second Drop-In Setup:** Point `OPENAI_BASE_URL` or `ANTHROPIC_BASE_URL` at `http://127.0.0.1:4318` — zero SDK instrumentation, works with Claude Code, Cursor, Codex, OpenAI, Anthropic, xAI, Gemini, and Ollama.
- **Exact Decimal Cost Accounting:** Uses Blood's `pkg/decimal` for penny-exact USD tracking across input, output, and cached tokens.
- **Live Spend Kill-Switch:** Set a daily or session USD cap; TraceCask blocks runaway agent loops locally before they drain your API credit.
- **100% Local-First Privacy:** Prompts, source code, and tool calls never leave `127.0.0.1`. API keys and secrets are redacted before writing to SQLite.
- **Embedded Web Studio:** Sleek dark/light dashboard served directly from the binary — zero Node, zero Docker, zero external CDN.

## Documentation
- [Three-Gate & 100-Point Evaluation](docs/EVALUATION.md)
- [Product & Architecture Specification](docs/SPEC.md)

## Quick Build (Blood `0.0.26`)
```sh
blood check
blood test
blood lint
blood build tracecask.main --opt -o ./tracecask
```
