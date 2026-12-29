# TraceCask Benchmarks

All TraceCask numbers below were **measured on the host described in the Environment section** with the compiled `./tracecask` binary (Blood `0.0.26`, `--opt 3`) and the reproducible suite in [`benchmarks/bench.py`](../benchmarks/bench.py). They are single-run observations from one machine, not guarantees.

Langfuse figures are **documented requirements** from Langfuse's self-hosting documentation (7 Docker containers — `langfuse-web`, `langfuse-worker`, Postgres, Redis/Valkey, ClickHouse, MinIO, and the supporting proxy — with a 16 GiB RAM minimum and multi-GB container images). They were not re-measured on this host and are included only as an order-of-magnitude reference.

## Environment

| Field | Value |
|---|---|
| OS / kernel | `Linux-6.12.115+-x86_64-with-glibc2.41` (kernel `6.12.115+`) |
| CPU | Intel(R) Xeon(R) Processor, 8 logical cores |
| RAM | 15.63 GiB |
| Python | 3.13.5 |
| TraceCask | `tracecask 0.4.0` (binary `7,856,280` bytes) |
| Blood | `blood 0.0.26 (#9278c48e, store vintage #33f2e756)` |
| Measured (UTC) | 2026-12-29T11:55:16Z |

## Measured TraceCask results

| Metric | Measured value |
|---|---:|
| Binary size | **7.49 MB** |
| Cold start to HTTP 200 `/api/health` (median / p95 over 5 runs) | **2.67 ms / 4.56 ms** |
| Idle RSS (fresh server, 1 s settle) | **6.28 MB** |
| Proxy added latency (median / p99 over 100 local mock requests) | **46.73 ms / 54.12 ms** |
| SSE TTFT added latency (median / p99 over 100 local mock streams) | **1.81 ms / 28.13 ms** |
| Active RSS with 1,000 traces | **21.89 MB** |
| Active RSS with 10,000 traces | **22.38 MB** |
| `/api/stats` at 10,000 traces (p50 / p95, 40 queries) | **11.15 ms / 16.15 ms** |
| Filtered `/api/traces?provider=openai&model=gpt-4o-mini&limit=50` at 10,000 traces (p50 / p95, 40 queries) | **6.62 ms / 7.14 ms** |
| Fuzzy search `/api/traces?q=benchmark&fuzzy=1&limit=50` at 10,000 traces (p50 / p95, 20 queries) | **9.25 ms / 9.53 ms** |

Supporting measurements:

- 1,000 spans ingested through `POST /v1/traces` (OTLP/HTTP JSON) in **126.3 ms**; 9,000 additional spans in **1,211.7 ms**.
- Cold-start samples: `[4.56, 2.89, 2.67, 2.67, 2.65]` ms.
- Proxied request absolute latency (median / p99): 47.62 ms / 54.97 ms; proxied SSE TTFT (median / p99): 2.55 ms / 28.92 ms. The added-latency figures above subtract the direct mock-upstream request time and include TraceCask's local SQLite trace persistence for each proxied request.

## TraceCask (measured) vs. self-hosted Langfuse (documented)

| Dimension | TraceCask (measured on this host) | Langfuse self-hosted (documented requirements) |
|---|---|---|
| Deployment | 1 native binary, 0 containers | 7 Docker containers (Web, Worker, Postgres, Redis/Valkey, ClickHouse, MinIO, proxy) |
| Install size | 7.49 MB single binary | Multi-GB container images |
| Minimum RAM | 6.28 MB idle RSS measured | 16 GiB RAM minimum documented |
| Cold start | 2.67 ms median to healthy `/api/health` | Container stack startup (minutes, not a single process) |
| Active footprint | 21.89 MB RSS at 1,000 traces; 22.38 MB at 10,000 | 16 GiB RAM minimum documented |
| Query latency at 10k traces | 6.62–11.15 ms p50 local SQLite | Varies with the ClickHouse/Postgres deployment |

## Reproduce

```sh
blood check
blood test
blood build tracecask.main --opt 3 -o ./tracecask
python3 benchmarks/bench.py           # markdown report
python3 benchmarks/bench.py --json    # machine-readable results
```

The benchmark script is pure Python 3 stdlib and deterministic. It creates a temporary database and local mock upstream, measures cold start over 5 fresh server starts, idle RSS after a settle, 100 direct-vs-proxied JSON and SSE requests, active RSS after ingesting 1,000 traces over OTLP/HTTP, and p50/p95 query latency at 10,000 traces. Set `TRACECASK_BIN` or pass `--binary` to measure a binary at another path.
