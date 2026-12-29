#!/usr/bin/env python3
"""TraceCask Milestone 1 end-to-end test against the compiled native binary.

Usage:
    python3 tests/e2e.py            # uses ./tracecask (built with blood build ... --opt 3)
    TRACECASK_BIN=/path/to/tracecask python3 tests/e2e.py
"""

from __future__ import annotations

import http.client
import json
import os
import pathlib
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
BINARY = pathlib.Path(os.environ.get("TRACECASK_BIN", ROOT / "tracecask"))

SECRET = "sk-secret-1234567890"
ANTHROPIC_SECRET = "sk-ant-secret-0987654321"

MOCK_STATE = {
    "requests": [],
    "sse_body": b"",
    "openai_json_body": b"",
    "anthropic_json_body": b"",
    "lock": threading.Lock(),
}


def json_bytes(obj) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


OPENAI_JSON = {
    "id": "chatcmpl-json-1",
    "object": "chat.completion",
    "created": 1766990000,
    "model": "gpt-4o",
    "choices": [
        {
            "index": 0,
            "message": {"role": "assistant", "content": "Exact decimals keep spend truthful."},
            "finish_reason": "stop",
        }
    ],
    "usage": {
        "prompt_tokens": 1000,
        "completion_tokens": 500,
        "total_tokens": 1500,
        "prompt_tokens_details": {"cached_tokens": 200},
    },
}

ANTHROPIC_JSON = {
    "id": "msg_1",
    "type": "message",
    "role": "assistant",
    "model": "claude-sonnet-4-5",
    "content": [{"type": "text", "text": "Anthropic response via TraceCask."}],
    "stop_reason": "end_turn",
    "usage": {
        "input_tokens": 1000,
        "output_tokens": 500,
        "cache_read_input_tokens": 200,
    },
}

SSE_CHUNKS = [
    b'data: {"id":"chatcmpl-sse-1","object":"chat.completion.chunk","created":1766990000,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"role":"assistant","content":""},"finish_reason":null}]}\n\n',
    b'data: {"id":"chatcmpl-sse-1","object":"chat.completion.chunk","created":1766990000,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":"Hello"},"finish_reason":null}]}\n\n',
    b'data: {"id":"chatcmpl-sse-1","object":"chat.completion.chunk","created":1766990000,"model":"gpt-4o-mini","choices":[{"index":0,"delta":{"content":" from TraceCask"},"finish_reason":"stop"}]}\n\n',
    b'data: {"id":"chatcmpl-sse-1","object":"chat.completion.chunk","created":1766990000,"model":"gpt-4o-mini","choices":[],"usage":{"prompt_tokens":1000,"completion_tokens":250,"total_tokens":1250,"prompt_tokens_details":{"cached_tokens":200}}}\n\n',
    b"data: [DONE]\n\n",
]


class MockUpstream(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):  # keep test output clean
        return

    def _record(self, body: bytes):
        with MOCK_STATE["lock"]:
            MOCK_STATE["requests"].append(
                {
                    "method": self.command,
                    "path": self.path,
                    "headers": {k.lower(): v for k, v in self.headers.items()},
                    "body": body,
                }
            )

    def _read_body(self) -> bytes:
        length = int(self.headers.get("Content-Length", "0") or "0")
        return self.rfile.read(length) if length else b""

    def do_GET(self):
        self._record(b"")
        payload = json_bytes({"object": "list", "data": [{"id": "gpt-4o", "object": "model"}]})
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    def do_POST(self):
        raw = self._read_body()
        self._record(raw)
        try:
            req = json.loads(raw.decode("utf-8")) if raw else {}
        except Exception:
            req = {}
        if self.path.startswith("/v1/messages"):
            payload = json_bytes(ANTHROPIC_JSON)
            MOCK_STATE["anthropic_json_body"] = payload
            self._send_json(payload)
            return
        if self.path.startswith("/v1/chat/completions"):
            if req.get("stream") is True:
                self._send_sse()
                return
            payload = json_bytes(OPENAI_JSON)
            MOCK_STATE["openai_json_body"] = payload
            self._send_json(payload)
            return
        self.send_response(404)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def _send_json(self, payload: bytes):
        time.sleep(0.03)
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)
        self.wfile.flush()

    def _send_sse(self):
        full = b"".join(SSE_CHUNKS)
        MOCK_STATE["sse_body"] = full
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "close")
        self.end_headers()
        for chunk in SSE_CHUNKS:
            self.wfile.write(chunk)
            self.wfile.flush()
            time.sleep(0.12)
        self.close_connection = True


def free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def wait_for_health(port: int, proc: subprocess.Popen, timeout: float = 12.0):
    deadline = time.time() + timeout
    last_err = None
    while time.time() < deadline:
        if proc.poll() is not None:
            out = proc.stdout.read().decode("utf-8", "replace") if proc.stdout else ""
            raise RuntimeError(f"tracecask exited early with {proc.returncode}:\n{out}")
        try:
            conn = http.client.HTTPConnection("127.0.0.1", port, timeout=1)
            conn.request("GET", "/api/health")
            resp = conn.getresponse()
            body = resp.read()
            conn.close()
            if resp.status == 200 and json.loads(body).get("ok") is True:
                return
        except Exception as exc:  # noqa: BLE001
            last_err = exc
        time.sleep(0.1)
    raise RuntimeError(f"tracecask did not become healthy on port {port}: {last_err}")


def http_request(port: int, method: str, path: str, body: bytes | None = None, headers: dict | None = None, timeout: float = 20.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    hdrs = {"Accept-Encoding": "identity"}
    if headers:
        hdrs.update(headers)
    conn.request(method, path, body=body, headers=hdrs)
    resp = conn.getresponse()
    data = resp.read()
    status = resp.status
    resp_headers = {k.lower(): v for k, v in resp.getheaders()}
    conn.close()
    return status, resp_headers, data


def get_json(port: int, path: str):
    status, headers, data = http_request(port, "GET", path)
    return status, json.loads(data.decode("utf-8")), data.decode("utf-8")


def check(cond: bool, message: str):
    if not cond:
        raise AssertionError(message)
    print(f"  PASS  {message}")


def rss_mb(pid: int) -> float:
    try:
        with open(f"/proc/{pid}/status", "r", encoding="utf-8") as fh:
            for line in fh:
                if line.startswith("VmRSS:"):
                    return int(line.split()[1]) / 1024.0
    except FileNotFoundError:
        return 0.0
    return 0.0


def wait_for_trace_count(port: int, expected: int, timeout: float = 4.0):
    deadline = time.time() + timeout
    last = None
    while time.time() < deadline:
        _, data, _ = get_json(port, "/api/traces?limit=50")
        last = data
        if len(data.get("traces", [])) >= expected:
            return data
        time.sleep(0.1)
    raise AssertionError(f"expected at least {expected} traces, got {last}")


def main() -> int:
    if not BINARY.exists():
        print(f"error: binary not found at {BINARY}. Build it with:\n"
              f"  /home/box/.blood/bin/blood build tracecask.main --opt 3 -o ./tracecask", file=sys.stderr)
        return 2

    tmpdir = pathlib.Path(tempfile.mkdtemp(prefix="tracecask-e2e-"))
    db_path = tmpdir / "traces.db"
    mock_port = free_port()
    mock_server = ThreadingHTTPServer(("127.0.0.1", mock_port), MockUpstream)
    mock_thread = threading.Thread(target=mock_server.serve_forever, daemon=True)
    mock_thread.start()
    mock_url = f"http://127.0.0.1:{mock_port}"
    port = free_port()

    proc = subprocess.Popen(
        [
            str(BINARY),
            "up",
            "--host", "127.0.0.1",
            "--port", str(port),
            "--db", str(db_path),
            "--openai-upstream", mock_url,
            "--anthropic-upstream", mock_url,
        ],
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        cwd=str(ROOT),
    )

    print(f"TraceCask binary: {BINARY} ({BINARY.stat().st_size / (1024 * 1024):.2f} MB)")
    print(f"mock upstream: {mock_url} · tracecask: http://127.0.0.1:{port} · db: {db_path}")
    try:
        wait_for_health(port, proc)

        common_headers = {
            "Authorization": f"Bearer {SECRET}",
            "x-api-key": ANTHROPIC_SECRET,
            "Content-Type": "application/json",
            "X-Session-Id": "e2e-session-1",
            "Accept-Encoding": "identity",
        }

        # 1) OpenAI JSON
        openai_req = {
            "model": "gpt-4o",
            "messages": [{"role": "user", "content": f"Reply concisely. My key is {SECRET}"}],
        }
        status, _, data = http_request(port, "POST", "/v1/chat/completions", json_bytes(openai_req), common_headers)
        check(status == 200, "OpenAI JSON proxy returns 200")
        check(data == MOCK_STATE["openai_json_body"], "OpenAI JSON response matches upstream verbatim")

        # 2) OpenAI SSE streaming
        sse_req = {
            "model": "gpt-4o-mini",
            "stream": True,
            "messages": [{"role": "user", "content": "Say hello from TraceCask"}],
        }
        t0 = time.time()
        status, sse_headers, sse_data = http_request(port, "POST", "/v1/chat/completions", json_bytes(sse_req), common_headers)
        sse_elapsed = time.time() - t0
        check(status == 200, "OpenAI SSE proxy returns 200")
        check("text/event-stream" in sse_headers.get("content-type", ""), "SSE response keeps text/event-stream content type")
        check(sse_data == MOCK_STATE["sse_body"], "OpenAI SSE stream passes through verbatim")
        check(sse_elapsed >= 0.35, "SSE chunks were delivered over the upstream stream window")

        # 3) Anthropic JSON with explicit X-TraceCask-Upstream override header
        anthropic_req = {
            "model": "claude-sonnet-4-5",
            "max_tokens": 256,
            "messages": [{"role": "user", "content": "Hello Anthropic"}],
        }
        over_headers = dict(common_headers)
        over_headers["X-TraceCask-Upstream"] = mock_url
        status, _, data = http_request(port, "POST", "/v1/messages", json_bytes(anthropic_req), over_headers)
        check(status == 200, "Anthropic proxy returns 200")
        check(data == MOCK_STATE["anthropic_json_body"], "Anthropic response matches upstream verbatim")

        # Upstream header forwarding checks
        with MOCK_STATE["lock"]:
            recorded = list(MOCK_STATE["requests"])
        check(len(recorded) == 3, "mock upstream saw exactly 3 proxied requests")
        for r in recorded:
            check(r["headers"].get("authorization") == f"Bearer {SECRET}", f"{r['path']} forwarded Authorization intact")
            check("x-tracecask-upstream" not in r["headers"], f"{r['path']} stripped X-TraceCask-Upstream")
        check(recorded[2]["headers"].get("x-api-key") == ANTHROPIC_SECRET, "Anthropic x-api-key forwarded intact")

        # Trace persistence & exact costs
        time.sleep(0.25)
        _, listing, listing_raw = get_json(port, "/api/traces?limit=50")
        traces = listing["traces"]
        check(len(traces) == 3, "GET /api/traces reports exactly 3 traces")
        by_model = {t["model"]: t for t in traces}
        t_openai = by_model.get("gpt-4o")
        t_mini = by_model.get("gpt-4o-mini")
        t_claude = by_model.get("claude-sonnet-4-5")
        check(t_openai is not None and t_mini is not None and t_claude is not None, "all three models are recorded")

        check(t_openai["cost_usd"] == "0.007250" and t_openai["cost_micro_usd"] == 7250, "gpt-4o exact decimal cost is 0.007250 (7250 micro-USD)")
        check(t_mini["cost_usd"] == "0.000285" and t_mini["cost_micro_usd"] == 285, "gpt-4o-mini SSE exact cost is 0.000285 (285 micro-USD)")
        check(t_claude["cost_usd"] == "0.010560" and t_claude["cost_micro_usd"] == 10560, "claude-sonnet-4-5 exact cost is 0.010560 (10560 micro-USD)")
        check(t_openai["provider"] == "openai" and t_claude["provider"] == "anthropic", "providers are classified per endpoint")
        check(t_openai["input_tokens"] == 1000 and t_openai["output_tokens"] == 500 and t_openai["cached_tokens"] == 200, "OpenAI JSON usage parsed")
        check(t_mini["input_tokens"] == 1000 and t_mini["output_tokens"] == 250 and t_mini["cached_tokens"] == 200, "OpenAI SSE usage assembled from stream")
        check(t_claude["input_tokens"] == 1200 and t_claude["output_tokens"] == 500 and t_claude["cached_tokens"] == 200, "Anthropic usage incl. cache read parsed")
        check(t_mini["is_stream"] is True and t_openai["is_stream"] is False and t_claude["is_stream"] is False, "stream flags detected correctly")
        for t in traces:
            check(t["ttft_ms"] > 0 and t["latency_ms"] > 0, f"{t['model']} has non-zero TTFT and latency")
        check(t_mini["latency_ms"] >= 300, "SSE trace latency reflects the full streaming window")

        # Stats
        stats_status, stats, stats_raw = get_json(port, "/api/stats")
        check(stats_status == 200, "GET /api/stats returns 200")
        check(stats["total_requests"] == 3, "stats total_requests == 3")
        check(stats["total_input_tokens"] == 3200 and stats["total_output_tokens"] == 1250, "stats token totals are exact")
        check(stats["total_tokens"] == 4450, "stats total_tokens == 4450")
        check(stats["total_cached_tokens"] == 600, "stats cached tokens == 600")
        check(stats["total_cost_micro_usd"] == 18095 and stats["total_cost_usd"] == "0.018095", "stats total exact USD == 0.018095")
        check(stats["today_cost_usd"] == "0.018095", "stats today USD == 0.018095")
        check(abs(stats["avg_latency_ms"]) > 0 and abs(stats["avg_ttft_ms"]) > 0, "stats averages are non-zero")
        check(len(stats["models"]) == 3 and len(stats["providers"]) == 2, "stats breakdowns group by model and provider")

        # Detail endpoint + redaction
        detail_status, detail, detail_raw = get_json(port, f"/api/traces/{t_openai['id']}")
        check(detail_status == 200 and detail["id"] == t_openai["id"], "GET /api/traces/:id returns the trace")
        check("[REDACTED]" in detail["request_headers_json"], "stored request headers show [REDACTED]")
        combined_api = listing_raw + stats_raw + detail_raw
        for secret in (SECRET, ANTHROPIC_SECRET):
            check(secret not in combined_api, f"secret {secret[:8]}… absent from API responses")
            for f in tmpdir.glob("traces.db*"):
                check(secret.encode() not in f.read_bytes(), f"secret {secret[:8]}… absent from {f.name}")
        check(SECRET not in detail["request_body"], "secret pattern redacted inside stored request body")

        # Web Studio
        home_status, home_headers, home_data = http_request(port, "GET", "/")
        home_text = home_data.decode("utf-8", "replace")
        check(home_status == 200 and "text/html" in home_headers.get("content-type", ""), "GET / returns 200 HTML")
        check("<title>TraceCask" in home_text and "Live Traces" in home_text and "Quick Connect" in home_text, "Web Studio HTML has expected sections")
        check("Send Local Demo Trace" in home_text and "/api/events" in home_text, "Web Studio includes demo button and live SSE hook")
        check("script src=\"http" not in home_text and "href=\"http" not in home_text, "Web Studio has zero external script/link CDN dependencies")

        # SSE /api/events + demo trace
        sse_result = {"events": [], "error": None}

        def read_sse():
            try:
                conn = http.client.HTTPConnection("127.0.0.1", port, timeout=8)
                conn.request("GET", "/api/events")
                resp = conn.getresponse()
                assert resp.status == 200
                deadline = time.time() + 5
                while time.time() < deadline:
                    line = resp.readline()
                    if not line:
                        break
                    text = line.decode("utf-8", "replace").rstrip("\r\n")
                    sse_result["events"].append(text)
                    if text.startswith("data:") and "demo-session" in text:
                        break
                conn.close()
            except Exception as exc:  # noqa: BLE001
                sse_result["error"] = repr(exc)

        sse_thread = threading.Thread(target=read_sse, daemon=True)
        sse_thread.start()
        time.sleep(0.25)
        demo_status, _, demo_raw = http_request(port, "POST", "/api/demo-trace", b"{}", {"Content-Type": "application/json"})
        demo = json.loads(demo_raw.decode("utf-8"))
        check(demo_status == 201 and demo["provider"] == "demo", "POST /api/demo-trace records a demo trace")
        check(demo["created_at_ms"] > 0, "demo trace has a real created_at_ms")
        sse_thread.join(timeout=6)
        check(sse_result["error"] is None, f"SSE client connected cleanly ({sse_result['error']})")
        check(any(e.startswith("event: trace") for e in sse_result["events"]) or any("demo-session" in e for e in sse_result["events"]), "SSE /api/events delivered the new trace event")

        # Budget kill-switch
        budget_body = json_bytes({"daily_budget_usd": "0.000001", "budget_enabled": True})
        status, _, braw = http_request(port, "POST", "/api/budget", budget_body, {"Content-Type": "application/json"})
        budget = json.loads(braw.decode("utf-8"))
        check(status == 200 and budget["enabled"] is True and budget["exceeded"] is True, "POST /api/budget arms the guardrail and reports exceeded")
        before_requests = len(recorded)
        with MOCK_STATE["lock"]:
            before_mock = len(MOCK_STATE["requests"])
        status, _, blocked_raw = http_request(port, "POST", "/v1/chat/completions", json_bytes(openai_req), common_headers)
        blocked = json.loads(blocked_raw.decode("utf-8"))
        check(status == 429, "budget guardrail blocks the next proxy request with HTTP 429")
        check(blocked.get("error", {}).get("type") == "tracecask_budget_exceeded", "429 body has tracecask_budget_exceeded error type")
        check(blocked.get("error", {}).get("message") == "Daily USD budget exceeded", "429 body has the expected message")
        with MOCK_STATE["lock"]:
            after_mock = len(MOCK_STATE["requests"])
        check(after_mock == before_mock, "blocked request never reached the upstream")
        _, listing2, _ = get_json(port, "/api/traces?limit=50")
        blocked_traces = [t for t in listing2["traces"] if t["status_code"] == 429]
        check(len(listing2["traces"]) == 5, "4 success/demo traces plus 1 blocked trace are stored")
        check(len(blocked_traces) == 1 and "budget" in blocked_traces[0]["error_message"].lower(), "blocked request is recorded as a 429 trace")
        check(int(before_requests) == 3, "upstream request counter stayed consistent before blocking")

        # Idle footprint
        time.sleep(1.0)
        size_mb = BINARY.stat().st_size / (1024 * 1024)
        idle_rss = rss_mb(proc.pid)
        check(idle_rss > 0, "idle RSS measured from /proc")

        print("\n=== E2E SUMMARY ===")
        print(f"binary_size_mb : {size_mb:.2f}")
        print(f"idle_rss_mb    : {idle_rss:.2f}")
        print(f"traces         : {len(listing2['traces'])}")
        print(f"total_cost_usd : {stats['total_cost_usd']} (before demo/blocked)")
        print("ALL E2E CHECKS PASSED")
        return 0
    finally:
        try:
            proc.terminate()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                proc.kill()
        except Exception:
            pass
        mock_server.shutdown()
        mock_server.server_close()
        shutil.rmtree(tmpdir, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
