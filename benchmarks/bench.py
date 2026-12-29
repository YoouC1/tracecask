#!/usr/bin/env python3
"""TraceCask reproducible benchmark suite (pure Python 3 stdlib).

Measures the compiled ./tracecask binary on the current Linux host:
  1. Binary size (MB)
  2. Cold start to HTTP 200 /api/health (median/p95 over 5 runs)
  3. Idle RSS (MB) after settle
  4. Proxy latency overhead and SSE TTFT overhead vs a local mock upstream
     (median/p99 over 100 requests each)
  5. Active RSS (MB) after ingesting 1,000 traces
  6. SQLite query latency at 10,000 traces: /api/stats, filtered /api/traces,
     and fuzzy search (p50/p95)

Usage:
    python3 benchmarks/bench.py            # markdown report
    python3 benchmarks/bench.py --json     # machine-readable JSON
    TRACECASK_BIN=/path/to/tracecask python3 benchmarks/bench.py
"""

from __future__ import annotations

import argparse
import http.client
import json
import math
import os
import pathlib
import platform
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

ROOT = pathlib.Path(__file__).resolve().parent.parent
DEFAULT_BINARY = pathlib.Path(os.environ.get("TRACECASK_BIN", ROOT / "tracecask"))

COLD_START_RUNS = 5
LATENCY_REQUESTS = 100
SSE_CHUNKS = 4
STATS_QUERIES = 40
FILTER_QUERIES = 40
FUZZY_QUERIES = 20
INGEST_BATCH = 1000

MOCK_USAGE = {
    "prompt_tokens": 1000,
    "completion_tokens": 100,
    "total_tokens": 1100,
    "prompt_tokens_details": {"cached_tokens": 100},
}


def json_bytes(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


OPENAI_RESPONSE = {
    "id": "chatcmpl-bench",
    "object": "chat.completion",
    "created": 1766990000,
    "model": "gpt-4o-mini",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Benchmark reply."},
            "finish_reason": "stop",
        }
    ],
    "usage": MOCK_USAGE,
}


class MockUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):
        return

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length) if length else b""

    def do_POST(self):
        raw = self._read_body()
        try:
            req = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            req = {}
        if req.get("stream") is True:
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream; charset=utf-8")
            self.send_header("Cache-Control", "no-cache")
            self.send_header("Connection", "close")
            self.end_headers()
            for i in range(SSE_CHUNKS):
                chunk = {
                    "id": "chatcmpl-bench-sse",
                    "object": "chat.completion.chunk",
                    "model": "gpt-4o-mini",
                    "choices": [{"index": 0, "delta": {"content": "tok"}, "finish_reason": None}],
                }
                line = b"data: " + json_bytes(chunk) + b"\n\n"
                try:
                    self.wfile.write(line)
                    self.wfile.flush()
                except (BrokenPipeError, ConnectionResetError):
                    break
                if i == 0:
                    pass
                else:
                    time.sleep(0.01)
            final = {
                "id": "chatcmpl-bench-sse",
                "object": "chat.completion.chunk",
                "model": "gpt-4o-mini",
                "choices": [],
                "usage": MOCK_USAGE,
            }
            try:
                self.wfile.write(b"data: " + json_bytes(final) + b"\n\ndata: [DONE]\n\n")
                self.wfile.flush()
            except (BrokenPipeError, ConnectionResetError):
                pass
            self.close_connection = True
            return
        payload = json_bytes(OPENAI_RESPONSE)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def percentile(values, pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    rank = max(1, int(math.ceil((pct / 100.0) * len(ordered))))
    return ordered[min(rank - 1, len(ordered) - 1)]


def rss_mb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except FileNotFoundError:
        return 0.0
    return 0.0


def http_request(port: int, method: str, path: str, body: bytes | None = None, headers: dict | None = None, timeout: float = 30.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    hdrs = {"Accept-Encoding": "identity"}
    if headers:
        hdrs.update(headers)
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    status = resp.status
    conn.close()
    return status, data


def timed_http_request(port: int, method: str, path: str, body: bytes | None, headers: dict | None) -> tuple[int, float]:
    t0 = time.perf_counter()
    status, _ = http_request(port, method, path, body, headers)
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    return status, elapsed_ms


def timed_sse_ttft(port: int, path: str, body: bytes, headers: dict) -> float:
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=30.0)
    t0 = time.perf_counter()
    conn.request("POST", path, body=body, headers=headers)
    resp = conn.getresponse()
    first_line = resp.readline()
    elapsed_ms = (time.perf_counter() - t0) * 1000.0
    while resp.readline():
        pass
    conn.close()
    if not first_line:
        raise RuntimeError("SSE upstream returned an empty stream")
    return elapsed_ms


def wait_health(port: int, proc: subprocess.Popen, timeout: float = 15.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            raise RuntimeError(f"tracecask exited early with {proc.returncode}")
        try:
            status, data = http_request(port, "GET", "/api/health", timeout=1.0)
            if status == 200 and json.loads(data).get("ok") is True:
                return
        except Exception:
            pass
        time.sleep(0.005)
    raise RuntimeError("tracecask did not become healthy")


def start_server(binary: pathlib.Path, port: int, db_path: pathlib.Path, mock_url: str = "") -> subprocess.Popen:
    cmd = [
        str(binary),
        "up",
        "--host", "127.0.0.1",
        "--port", str(port),
        "--db", str(db_path),
    ]
    if mock_url:
        cmd += ["--openai-upstream", mock_url, "--anthropic-upstream", mock_url]
    proc = subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=str(ROOT))
    wait_health(port, proc)
    return proc


def stop_server(proc: subprocess.Popen) -> None:
    if proc is None:
        return
    try:
        proc.terminate()
        try:
            proc.wait(timeout=3)
        except subprocess.TimeoutExpired:
            proc.kill()
            proc.wait(timeout=3)
    except Exception:
        pass


def otlp_attr(key: str, value) -> dict:
    if isinstance(value, bool):
        val = {"boolValue": value}
    elif isinstance(value, int):
        val = {"intValue": str(value)}
    else:
        val = {"stringValue": str(value)}
    return {"key": key, "value": val}


def otlp_batch(start_index: int, count: int) -> bytes:
    base_ns = int(time.time() * 1000) * 1_000_000
    spans = []
    for i in range(start_index, start_index + count):
        spans.append(
            {
                "traceId": f"{i + 1:032x}",
                "spanId": f"{i + 1:016x}",
                "parentSpanId": "",
                "name": "bench.llm",
                "kind": 3,
                "startTimeUnixNano": str(base_ns),
                "endTimeUnixNano": str(base_ns + 25_000_000),
                "attributes": [
                    otlp_attr("gen_ai.system", "openai"),
                    otlp_attr("gen_ai.request.model", "gpt-4o-mini"),
                    otlp_attr("gen_ai.usage.input_tokens", 100),
                    otlp_attr("gen_ai.usage.output_tokens", 50),
                    otlp_attr("gen_ai.prompt", f"benchmark prompt {i}"),
                    otlp_attr("gen_ai.completion", f"benchmark completion {i}"),
                    otlp_attr("session.id", f"bench-session-{i % 100}"),
                ],
            }
        )
    payload = {"resourceSpans": [{"scopeSpans": [{"scope": {"name": "tracecask-bench"}, "spans": spans}]}]}
    return json_bytes(payload)


def ingest_otlp(port: int, start_index: int, count: int) -> None:
    status, raw = http_request(
        port,
        "POST",
        "/v1/traces",
        otlp_batch(start_index, count),
        {"Content-Type": "application/json"},
        timeout=120.0,
    )
    if status != 200:
        raise RuntimeError(f"OTLP ingest failed with {status}: {raw[:200]!r}")


def measure_cold_start(binary: pathlib.Path, tmpdir: pathlib.Path) -> list[float]:
    runs = []
    for i in range(COLD_START_RUNS):
        port = free_port()
        db_path = tmpdir / f"cold-{i}.db"
        t0 = time.perf_counter()
        proc = subprocess.Popen(
            [str(binary), "up", "--host", "127.0.0.1", "--port", str(port), "--db", str(db_path)],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            cwd=str(ROOT),
        )
        try:
            deadline = time.time() + 15.0
            ready_ms = 0.0
            while time.time() < deadline:
                if proc.poll() is not None:
                    raise RuntimeError(f"tracecask exited early with {proc.returncode}")
                try:
                    status, data = http_request(port, "GET", "/api/health", timeout=0.5)
                    if status == 200 and json.loads(data).get("ok") is True:
                        ready_ms = (time.perf_counter() - t0) * 1000.0
                        break
                except Exception:
                    pass
                time.sleep(0.002)
            if ready_ms <= 0.0:
                raise RuntimeError("cold start did not reach /api/health")
            runs.append(ready_ms)
        finally:
            stop_server(proc)
    return runs


def hardware_metadata() -> dict:
    cpu_model = "unknown"
    try:
        with open("/proc/cpuinfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.lower().startswith("model name"):
                    cpu_model = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    mem_total_gb = 0.0
    try:
        with open("/proc/meminfo", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("MemTotal:"):
                    mem_total_gb = int(line.split()[1]) / (1024.0 * 1024.0)
                    break
    except OSError:
        pass
    return {
        "os": platform.platform(),
        "kernel": platform.release(),
        "cpu_model": cpu_model,
        "cpu_count": os.cpu_count() or 0,
        "mem_total_gb": round(mem_total_gb, 2),
        "python": platform.python_version(),
    }


def tool_version(cmd: list[str]) -> str:
    try:
        out = subprocess.run(cmd, capture_output=True, text=True, timeout=10, cwd=str(ROOT))
        text = (out.stdout or out.stderr).strip().splitlines()
        return text[0].strip() if text else ""
    except Exception:
        return ""


def main() -> int:
    parser = argparse.ArgumentParser(description="TraceCask reproducible benchmark suite")
    parser.add_argument("--json", action="store_true", help="emit machine-readable JSON only")
    parser.add_argument("--binary", default=str(DEFAULT_BINARY), help="path to the compiled tracecask binary")
    args = parser.parse_args()

    binary = pathlib.Path(args.binary)
    if not binary.exists():
        print(f"error: binary not found at {binary}; build it with:\n"
              f"  blood build tracecask.main --opt 3 -o ./tracecask", file=sys.stderr)
        return 2

    metrics: dict = {}
    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="tracecask-bench-"))
    mock_server = None
    proc = None
    try:
        binary_bytes = binary.stat().st_size
        metrics["binary_size_mb"] = round(binary_bytes / (1024.0 * 1024.0), 2)
        metrics["binary_size_bytes"] = binary_bytes

        cold_runs = measure_cold_start(binary, tmpdir)
        metrics["cold_start_runs_ms"] = [round(x, 2) for x in cold_runs]
        metrics["cold_start_median_ms"] = round(statistics.median(cold_runs), 2)
        metrics["cold_start_p95_ms"] = round(percentile(cold_runs, 95), 2)

        mock_port = free_port()
        mock_server = ThreadingHTTPServer(("127.0.0.1", mock_port), MockUpstream)
        threading.Thread(target=mock_server.serve_forever, daemon=True).start()
        mock_url = f"http://127.0.0.1:{mock_port}"

        port = free_port()
        db_path = tmpdir / "bench.db"
        proc = start_server(binary, port, db_path, mock_url)

        time.sleep(1.0)
        metrics["idle_rss_mb"] = round(rss_mb(proc.pid), 2)

        json_body = json_bytes(
            {"model": "gpt-4o-mini", "messages": [{"role": "user", "content": "benchmark latency probe"}]}
        )
        headers = {"Content-Type": "application/json", "Authorization": "Bearer sk-benchmark-000000"}
        proxy_latency_deltas = []
        proxy_latencies = []
        for _ in range(LATENCY_REQUESTS):
            _, direct_ms = timed_http_request(mock_port, "POST", "/v1/chat/completions", json_body, headers)
            status, proxied_ms = timed_http_request(port, "POST", "/v1/chat/completions", json_body, headers)
            if status != 200:
                raise RuntimeError(f"proxied request returned {status}")
            proxy_latencies.append(proxied_ms)
            proxy_latency_deltas.append(proxied_ms - direct_ms)
        metrics["proxy_overhead_median_ms"] = round(statistics.median(proxy_latency_deltas), 2)
        metrics["proxy_overhead_p99_ms"] = round(percentile(proxy_latency_deltas, 99), 2)
        metrics["proxy_latency_median_ms"] = round(statistics.median(proxy_latencies), 2)
        metrics["proxy_latency_p99_ms"] = round(percentile(proxy_latencies, 99), 2)
        metrics["proxy_requests"] = LATENCY_REQUESTS

        sse_body = json_bytes(
            {"model": "gpt-4o-mini", "stream": True, "messages": [{"role": "user", "content": "stream probe"}]}
        )
        ttft_deltas = []
        ttft_proxied = []
        for _ in range(LATENCY_REQUESTS):
            direct_ttft = timed_sse_ttft(mock_port, "/v1/chat/completions", sse_body, headers)
            proxied_ttft = timed_sse_ttft(port, "/v1/chat/completions", sse_body, headers)
            ttft_proxied.append(proxied_ttft)
            ttft_deltas.append(proxied_ttft - direct_ttft)
        metrics["sse_ttft_overhead_median_ms"] = round(statistics.median(ttft_deltas), 2)
        metrics["sse_ttft_overhead_p99_ms"] = round(percentile(ttft_deltas, 99), 2)
        metrics["sse_ttft_proxied_median_ms"] = round(statistics.median(ttft_proxied), 2)
        metrics["sse_ttft_proxied_p99_ms"] = round(percentile(ttft_proxied, 99), 2)
        metrics["sse_requests"] = LATENCY_REQUESTS

        stop_server(proc)
        proc = None

        # 1,000-trace active RSS on a fresh server/database.
        port_active = free_port()
        db_active = tmpdir / "active.db"
        proc = start_server(binary, port_active, db_active)
        t_ingest = time.perf_counter()
        ingest_otlp(port_active, 0, INGEST_BATCH)
        metrics["ingest_1000_spans_ms"] = round((time.perf_counter() - t_ingest) * 1000.0, 1)
        timeout_deadline = time.time() + 30.0
        while time.time() < timeout_deadline:
            status, raw = http_request(port_active, "GET", "/api/traces?limit=1")
            if status == 200 and json.loads(raw).get("count", 0) >= 1000:
                break
            time.sleep(0.05)
        http_request(port_active, "GET", "/api/traces?limit=100")
        time.sleep(0.5)
        metrics["active_rss_1000_traces_mb"] = round(rss_mb(proc.pid), 2)
        metrics["seeded_traces_1000"] = 1000

        # Grow to 10,000 traces for SQLite query benchmarks.
        t_seed = time.perf_counter()
        for batch in range(1, 10):
            ingest_otlp(port_active, batch * INGEST_BATCH, INGEST_BATCH)
        metrics["ingest_9000_more_spans_ms"] = round((time.perf_counter() - t_seed) * 1000.0, 1)
        timeout_deadline = time.time() + 60.0
        while time.time() < timeout_deadline:
            status, raw = http_request(port_active, "GET", "/api/traces?limit=1")
            if status == 200 and json.loads(raw).get("count", 0) >= 10000:
                break
            time.sleep(0.05)
        _, raw_count = http_request(port_active, "GET", "/api/traces?limit=1")
        metrics["seeded_traces_10000"] = json.loads(raw_count).get("count", 0)
        metrics["active_rss_10000_traces_mb"] = round(rss_mb(proc.pid), 2)

        def bench_queries(path: str, iterations: int) -> dict:
            samples = []
            for _ in range(iterations):
                status, elapsed = timed_http_request(port_active, "GET", path, None, None)
                if status != 200:
                    raise RuntimeError(f"GET {path} returned {status}")
                samples.append(elapsed)
            return {
                "p50_ms": round(percentile(samples, 50), 2),
                "p95_ms": round(percentile(samples, 95), 2),
                "iterations": iterations,
            }

        metrics["query_stats"] = bench_queries("/api/stats", STATS_QUERIES)
        metrics["query_filtered_traces"] = bench_queries(
            "/api/traces?provider=openai&model=gpt-4o-mini&limit=50", FILTER_QUERIES
        )
        metrics["query_fuzzy_search"] = bench_queries("/api/traces?q=benchmark&fuzzy=1&limit=50", FUZZY_QUERIES)
        metrics["dataset_traces"] = metrics["seeded_traces_10000"]

        metadata = hardware_metadata()
        metadata["tracecask_version"] = tool_version([str(binary), "version"])
        blood = os.environ.get("BLOOD", str(pathlib.Path("/home/box/.blood/bin/blood")))
        if not pathlib.Path(blood).exists():
            blood = shutil.which("blood") or "blood"
        metadata["blood_version"] = tool_version([blood, "--version"])
        metadata["measured_at_utc"] = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
        metrics["environment"] = metadata

        if args.json:
            print(json.dumps(metrics, indent=2, sort_keys=True))
        else:
            print(render_markdown(metrics))
        return 0
    finally:
        stop_server(proc)
        if mock_server is not None:
            mock_server.shutdown()
            mock_server.server_close()
        shutil.rmtree(tmpdir, ignore_errors=True)


def render_markdown(m: dict) -> str:
    env = m["environment"]
    lines = [
        "## TraceCask measured benchmarks",
        "",
        f"Measured on `{env['os']}` · CPU: {env['cpu_model']} ({env['cpu_count']} logical cores) · "
        f"RAM: {env['mem_total_gb']} GiB · Python {env['python']} · {m['environment']['tracecask_version']} · "
        f"Blood `{env['blood_version']}` · {env['measured_at_utc']}",
        "",
        "| Metric | Measured value |",
        "|---|---:|",
        f"| Binary size | {m['binary_size_mb']} MB |",
        f"| Cold start to HTTP 200 `/api/health` (median / p95 over {COLD_START_RUNS} runs) | {m['cold_start_median_ms']} ms / {m['cold_start_p95_ms']} ms |",
        f"| Idle RSS | {m['idle_rss_mb']} MB |",
        f"| Proxy added latency (median / p99 over {m['proxy_requests']} requests) | {m['proxy_overhead_median_ms']} ms / {m['proxy_overhead_p99_ms']} ms |",
        f"| SSE TTFT added latency (median / p99 over {m['sse_requests']} requests) | {m['sse_ttft_overhead_median_ms']} ms / {m['sse_ttft_overhead_p99_ms']} ms |",
        f"| Active RSS with 1,000 traces | {m['active_rss_1000_traces_mb']} MB |",
        f"| Active RSS with 10,000 traces | {m['active_rss_10000_traces_mb']} MB |",
        f"| `/api/stats` at {m['dataset_traces']:,} traces (p50 / p95) | {m['query_stats']['p50_ms']} ms / {m['query_stats']['p95_ms']} ms |",
        f"| Filtered `/api/traces` at {m['dataset_traces']:,} traces (p50 / p95) | {m['query_filtered_traces']['p50_ms']} ms / {m['query_filtered_traces']['p95_ms']} ms |",
        f"| Fuzzy search `/api/traces?fuzzy=1` at {m['dataset_traces']:,} traces (p50 / p95) | {m['query_fuzzy_search']['p50_ms']} ms / {m['query_fuzzy_search']['p95_ms']} ms |",
        "",
        f"Ingest: 1,000 spans in {m['ingest_1000_spans_ms']} ms, 9,000 more in {m['ingest_9000_more_spans_ms']} ms (OTLP/HTTP JSON).",
    ]
    return "\n".join(lines)


if __name__ == "__main__":
    sys.exit(main())
