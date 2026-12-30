#!/usr/bin/env python3
"""TraceCask Milestone 1 end-to-end test against the compiled native binary.

Usage:
    python3 tests/e2e.py            # uses ./tracecask (built with blood build ... --opt 3)
    TRACECASK_BIN=/path/to/tracecask python3 tests/e2e.py
"""

from __future__ import annotations

import csv
import functools
import hashlib
import http.client
import json
import os
import pathlib
import select
import shutil
import socket
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from http.server import BaseHTTPRequestHandler, SimpleHTTPRequestHandler, ThreadingHTTPServer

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
            payload_obj = dict(OPENAI_JSON)
            if req.get("model"):
                payload_obj["model"] = req["model"]
            payload = json_bytes(payload_obj)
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

        # ===== Milestone 2: replay, diff, importers, fuzzy search =====
        status, _, reset_raw = http_request(
            port, "POST", "/api/budget",
            json_bytes({"daily_budget_usd": "10.00", "budget_enabled": False}),
            {"Content-Type": "application/json"},
        )
        check(status == 200 and json.loads(reset_raw)["exceeded"] is False, "budget guardrail disabled for replay tests")

        replay_payload = {
            "model": "gpt-4o-mini",
            "temperature": 0.5,
            "max_tokens": 128,
            "system_prompt": "Replay system prompt.",
            "messages": [
                {"role": "user", "content": "Replay question with a new prompt and a decoy token sk-replay-secret-9876543210"}
            ],
            "upstream": mock_url,
            "api_key": SECRET,
        }
        status, _, replay_raw = http_request(
            port, "POST", f"/api/traces/{t_openai['id']}/replay",
            json_bytes(replay_payload),
            {"Content-Type": "application/json"},
        )
        replay = json.loads(replay_raw.decode("utf-8"))
        check(status == 201, "POST /api/traces/:id/replay returns 201")
        check(replay["parent_trace_id"] == t_openai["id"], "replay trace links to its parent via parent_trace_id")
        check(replay["model"] == "gpt-4o-mini", "replay applies the model override")
        check(replay["source"] == "replay", "replay trace is tagged with source=replay")
        check(replay["cost_usd"] == "0.000435" and replay["cost_micro_usd"] == 435, "replay exact decimal cost matches gpt-4o-mini pricing")
        check(replay["input_tokens"] == 1000 and replay["output_tokens"] == 500 and replay["cached_tokens"] == 200, "replay parses upstream usage")
        check("Replay question" in replay["request_body"] and "Replay system prompt." in replay["request_body"], "replay request body contains edited prompt and system prompt")
        check(SECRET not in replay_raw.decode("utf-8") and "sk-replay-secret-9876543210" not in replay_raw.decode("utf-8"), "replay response never exposes API keys")
        check("[REDACTED]" in replay["request_body"], "replay request body is redacted before persistence")
        with MOCK_STATE["lock"]:
            replay_req = MOCK_STATE["requests"][-1]
        replay_up = json.loads(replay_req["body"].decode("utf-8"))
        check(replay_up.get("model") == "gpt-4o-mini", "upstream received the overridden model")
        check(any(m.get("role") == "system" and "Replay system prompt." in str(m.get("content")) for m in replay_up.get("messages", [])), "upstream received the injected system prompt")
        check(replay_req["headers"].get("authorization") == f"Bearer {SECRET}", "replay forwarded the api_key override upstream")
        for f in tmpdir.glob("traces.db*"):
            raw_bytes = f.read_bytes()
            for secret in (SECRET, "sk-replay-secret-9876543210", ANTHROPIC_SECRET):
                check(secret.encode() not in raw_bytes, f"replay secrets absent from {f.name}")

        diff_status, diff, diff_raw = get_json(port, f"/api/diff?left={t_openai['id']}&right={replay['id']}")
        check(diff_status == 200, "GET /api/diff returns 200")
        check(diff["left_id"] == t_openai["id"] and diff["right_id"] == replay["id"], "diff ids match the requested traces")
        check(diff["left_model"] == "gpt-4o" and diff["right_model"] == "gpt-4o-mini" and diff["model_changed"] is True, "diff reports model change")
        check(diff["cost_delta_micro_usd"] == -6815 and diff["cost_delta_usd"] == "-0.006815", "diff reports exact decimal cost delta (-0.006815)")
        check(diff["latency_delta_ms"] == replay["latency_ms"] - t_openai["latency_ms"], "diff latency delta is exact")
        check(diff["ttft_delta_ms"] == replay["ttft_ms"] - t_openai["ttft_ms"], "diff TTFT delta is exact")
        check(diff["input_tokens_delta"] == 0 and diff["output_tokens_delta"] == 0 and diff["cached_tokens_delta"] == 0, "diff token deltas are present")
        check(diff["prompt_identical"] is False and diff["prompt_added"] >= 1 and diff["prompt_removed"] >= 1, "diff finds prompt changes")
        kinds = {ln["kind"] for h in diff["prompt_hunks"] for ln in h["lines"]}
        check("removed" in kinds and "added" in kinds, "diff prompt hunks contain removed and added lines")
        check(diff["response_identical"] is True, "diff detects identical response output")
        check("/api/diff" in home_text and "/replay" in home_text, "Web Studio wires the diff and replay endpoints")

        # Budget kill-switch blocks replay with 429
        status, _, _ = http_request(port, "POST", "/api/budget", json_bytes({"daily_budget_usd": "0.000001", "budget_enabled": True}), {"Content-Type": "application/json"})
        check(status == 200, "budget armed for replay guard test")
        with MOCK_STATE["lock"]:
            before_replay_block = len(MOCK_STATE["requests"])
        status, _, blocked_replay_raw = http_request(
            port, "POST", f"/api/traces/{t_openai['id']}/replay",
            json_bytes({"model": "gpt-4o-mini", "upstream": mock_url}),
            {"Content-Type": "application/json"},
        )
        check(status == 429, "replay is blocked with HTTP 429 when the budget is exceeded")
        blocked_replay = json.loads(blocked_replay_raw.decode("utf-8"))
        check(blocked_replay.get("error", {}).get("type") == "tracecask_budget_exceeded", "blocked replay uses the budget error type")
        with MOCK_STATE["lock"]:
            after_replay_block = len(MOCK_STATE["requests"])
        check(after_replay_block == before_replay_block, "blocked replay never reaches the upstream")
        _, blocked_list, _ = get_json(port, "/api/traces?limit=100")
        blocked_replays = [t for t in blocked_list["traces"] if t["status_code"] == 429 and t["parent_trace_id"] == t_openai["id"]]
        check(len(blocked_replays) == 1 and blocked_replays[0]["source"] == "replay", "blocked replay is persisted as a linked 429 trace")
        status, _, _ = http_request(port, "POST", "/api/budget", json_bytes({"daily_budget_usd": "10.00", "budget_enabled": False}), {"Content-Type": "application/json"})
        check(status == 200, "budget reset after replay guard test")

        # Local agent session importers
        fixtures = ROOT / "tests" / "fixtures"
        claude_dir = fixtures / "claude-code"
        codex_dir = fixtures / "codex"
        imp1 = subprocess.run(
            [str(BINARY), "import", "claude-code", "--path", str(claude_dir), "--db", str(db_path), "--json"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        check(imp1.returncode == 0, f"tracecask import claude-code exits 0 ({imp1.stderr.strip()})")
        claude_summary = json.loads(imp1.stdout)
        check(claude_summary["ok"] is True and claude_summary["imported"] == 1, "claude-code import imports one assistant span")
        check(claude_summary["files_scanned"] == 1, "claude-code import recursively discovers nested .jsonl files")
        check(claude_summary["total_cost_usd"] == "0.010560" and claude_summary["total_cost_micro_usd"] == 10560, "claude-code importer computes exact decimal cost")
        imp1b = subprocess.run(
            [str(BINARY), "import", "claude-code", "--path", str(claude_dir), "--db", str(db_path), "--json"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        claude_summary2 = json.loads(imp1b.stdout)
        check(claude_summary2["imported"] == 0 and claude_summary2["skipped_duplicates"] == 1, "claude-code re-import is idempotent")

        imp2 = subprocess.run(
            [str(BINARY), "import", "codex", "--path", str(codex_dir), "--db", str(db_path), "--json"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        check(imp2.returncode == 0, f"tracecask import codex exits 0 ({imp2.stderr.strip()})")
        codex_summary = json.loads(imp2.stdout)
        check(codex_summary["ok"] is True and codex_summary["imported"] == 1, "codex import imports one token-counted span")
        check(codex_summary["total_cost_usd"] == "0.007250" and codex_summary["total_cost_micro_usd"] == 7250, "codex importer computes exact decimal cost")
        imp2b = subprocess.run(
            [str(BINARY), "import", "codex", "--path", str(codex_dir), "--db", str(db_path), "--json"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        codex_summary2 = json.loads(imp2b.stdout)
        check(codex_summary2["imported"] == 0 and codex_summary2["skipped_duplicates"] == 1, "codex re-import is idempotent")

        dry_db = tmpdir / "dry-run.db"
        dry = subprocess.run(
            [str(BINARY), "import", "codex", "--path", str(codex_dir), "--db", str(dry_db), "--dry-run", "--json"],
            capture_output=True, text=True, cwd=str(ROOT),
        )
        dry_summary = json.loads(dry.stdout)
        check(dry.returncode == 0 and dry_summary["dry_run"] is True and dry_summary["imported"] == 1, "importer supports --dry-run")

        _, claude_list, _ = get_json(port, "/api/traces?source=claude-code&limit=10")
        check(len(claude_list["traces"]) == 1, "imported claude-code trace is filterable by source")
        c_trace = claude_list["traces"][0]
        check(c_trace["session_id"] == "fixture-claude-session" and c_trace["model"] == "claude-sonnet-4-5", "imported claude-code trace is tagged with session and model")
        check(c_trace["cost_usd"] == "0.010560" and c_trace["cost_micro_usd"] == 10560, "imported claude-code trace has exact cost")
        check("sk-claude-secret-1234567890" not in c_trace["request_body"] and "[REDACTED]" in c_trace["request_body"], "imported claude-code payload is redacted")
        _, codex_list, _ = get_json(port, "/api/traces?source=codex&limit=10")
        check(len(codex_list["traces"]) == 1, "imported codex trace is filterable by source")
        x_trace = codex_list["traces"][0]
        check(x_trace["session_id"] == "fixture-codex-session" and x_trace["cost_usd"] == "0.007250", "imported codex trace is tagged and costed exactly")
        check("sk-codex-secret-1234567890" not in x_trace["request_body"] and "[REDACTED]" in x_trace["request_body"], "imported codex payload is redacted")
        check("shell" in x_trace["response_body"], "imported codex trace preserves tool call names")
        for f in tmpdir.glob("traces.db*"):
            raw_bytes = f.read_bytes()
            for secret in ("sk-claude-secret-1234567890", "sk-codex-secret-1234567890"):
                check(secret.encode() not in raw_bytes, f"imported secret absent from {f.name}")

        # Fuzzy search ranked results & snippets
        f_status, fuzzy, fuzzy_raw = get_json(port, "/api/traces?q=decimals&fuzzy=1&limit=10")
        check(f_status == 200 and fuzzy["fuzzy"] is True, "GET /api/traces?fuzzy=1 returns ranked fuzzy results")
        check(len(fuzzy["traces"]) >= 1 and len(fuzzy["snippets"]) == len(fuzzy["traces"]), "fuzzy results include snippets per hit")
        check(fuzzy["traces"][0]["id"] == c_trace["id"], "fuzzy search ranks the exact response match first")
        check("decimals" in fuzzy["snippets"][0].lower(), "fuzzy snippet previews the matched text")
        check(fuzzy["scores"][0] >= fuzzy["scores"][-1], "fuzzy scores are returned in descending order")
        _, fuzzy_sub, _ = get_json(port, "/api/traces?q=dcmls&fuzzy=1&limit=10")
        check(any(t["id"] == c_trace["id"] for t in fuzzy_sub["traces"]), "fuzzy subsequence query matches the imported response")
        _, fuzzy_model, _ = get_json(port, "/api/traces?q=gpt-4o-mini&fuzzy=1&limit=10")
        check(len(fuzzy_model["traces"]) >= 2 and fuzzy_model["traces"][0]["model"] == "gpt-4o-mini", "fuzzy search ranks model matches highest")
        check(fuzzy_model["fields"][0] == "model", "fuzzy model match reports the model field snippet")
        check("fuzzy=1" in home_text and "Replay" in home_text and "Diff" in home_text, "Web Studio exposes diff, replay and fuzzy search UI")
        check(not any(secret in fuzzy_raw for secret in (SECRET, ANTHROPIC_SECRET)), "fuzzy search responses contain no secrets")

        # ===== Milestone 3: OTLP ingest, waterfalls, MCP, Waterfall Studio =====
        otlp_secret = "sk-otlp-secret-1234567890"
        base_ms = int(time.time() * 1000) - 5000
        base_ns = base_ms * 1_000_000
        otel_trace_id = "4bf92f3577b34da6a3ce929d0e0e4736"

        def otlp_attr(key, value):
            if isinstance(value, bool):
                val = {"boolValue": value}
            elif isinstance(value, int):
                val = {"intValue": str(value)}
            else:
                val = {"stringValue": str(value)}
            return {"key": key, "value": val}

        otlp_payload = {
            "resourceSpans": [
                {
                    "resource": {"attributes": [otlp_attr("service.name", "tracecask-e2e-agent")]},
                    "scopeSpans": [
                        {
                            "scope": {"name": "e2e-agent", "version": "1.0.0"},
                            "spans": [
                                {
                                    "traceId": otel_trace_id,
                                    "spanId": "00f067aa0ba902b7",
                                    "parentSpanId": "",
                                    "name": "agent.run",
                                    "kind": 1,
                                    "startTimeUnixNano": str(base_ns),
                                    "endTimeUnixNano": str(base_ns + 1_200_000_000),
                                    "status": {"code": 1},
                                    "attributes": [
                                        otlp_attr("gen_ai.system", "openai"),
                                        otlp_attr("gen_ai.request.model", "gpt-4o"),
                                        otlp_attr("gen_ai.usage.input_tokens", 1000),
                                        otlp_attr("gen_ai.usage.output_tokens", 500),
                                        otlp_attr("gen_ai.usage.cache_read_input_tokens", 200),
                                        otlp_attr("gen_ai.prompt", f"agent root prompt with {otlp_secret}"),
                                        otlp_attr("gen_ai.completion", "root agent completed"),
                                        otlp_attr("session.id", "otlp-session-1"),
                                    ],
                                },
                                {
                                    "traceId": otel_trace_id,
                                    "spanId": "b7ad6b7169203331",
                                    "parentSpanId": "00f067aa0ba902b7",
                                    "name": "llm.chat",
                                    "kind": 3,
                                    "startTimeUnixNano": str(base_ns + 100_000_000),
                                    "endTimeUnixNano": str(base_ns + 500_000_000),
                                    "attributes": [
                                        otlp_attr("llm.model_name", "gpt-4o-mini"),
                                        otlp_attr("llm.token_count.prompt", 1000),
                                        otlp_attr("llm.token_count.completion", 250),
                                        otlp_attr("llm.token_count.prompt_details.cache_read", 200),
                                        otlp_attr("gen_ai.ttft_ms", 150),
                                        otlp_attr("input.value", f"child alpha prompt with {otlp_secret}"),
                                        otlp_attr("output.value", "child alpha answer"),
                                    ],
                                },
                                {
                                    "traceId": otel_trace_id,
                                    "spanId": "a1b2c3d4e5f60718",
                                    "parentSpanId": "b7ad6b7169203331",
                                    "name": "tool.search",
                                    "kind": 1,
                                    "startTimeUnixNano": str(base_ns + 500_000_000),
                                    "endTimeUnixNano": str(base_ns + 850_000_000),
                                    "attributes": [
                                        otlp_attr("gen_ai.request.model", "claude-sonnet-4-5"),
                                        otlp_attr("gen_ai.usage.input_tokens", 1000),
                                        otlp_attr("gen_ai.usage.output_tokens", 500),
                                        otlp_attr("input.value", "tool search input"),
                                        otlp_attr("output.value", "tool search result"),
                                    ],
                                },
                                {
                                    "traceId": otel_trace_id,
                                    "spanId": "9f8e7d6c5b4a3210",
                                    "parentSpanId": "00f067aa0ba902b7",
                                    "name": "tool.fetch",
                                    "kind": 1,
                                    "startTimeUnixNano": str(base_ns + 900_000_000),
                                    "endTimeUnixNano": str(base_ns + 1_100_000_000),
                                    "attributes": [
                                        otlp_attr("gen_ai.request.model", "gpt-4o-mini"),
                                        otlp_attr("gen_ai.usage.input_tokens", 100),
                                        otlp_attr("gen_ai.usage.output_tokens", 50),
                                        otlp_attr("output.value", "parallel tool fetch result"),
                                    ],
                                },
                            ],
                        }
                    ],
                }
            ]
        }
        status, _, otlp_raw = http_request(
            port, "POST", "/v1/traces", json_bytes(otlp_payload), {"Content-Type": "application/json"}
        )
        check(status == 200 and json.loads(otlp_raw.decode("utf-8")).get("partialSuccess") == {}, "POST /v1/traces accepts OTLP/HTTP JSON and returns 200 partialSuccess")
        check(otlp_secret not in otlp_raw.decode("utf-8"), "OTLP response never echoes secrets")
        status, _, alias_raw = http_request(
            port, "POST", "/otlp/v1/traces",
            json_bytes({"resourceSpans": []}), {"Content-Type": "application/json"},
        )
        check(status == 200 and json.loads(alias_raw.decode("utf-8")).get("partialSuccess") == {}, "POST /otlp/v1/traces alias accepts OTLP JSON")
        status, _, bad_raw = http_request(
            port, "POST", "/v1/traces", b"{bad json", {"Content-Type": "application/json"}
        )
        check(status == 400 and json.loads(bad_raw.decode("utf-8")).get("error", {}).get("type") == "bad_request", "malformed OTLP JSON returns clean HTTP 400")

        _, otlp_list, otlp_list_raw = get_json(port, "/api/traces?source=otlp&limit=50")
        otlp_traces = otlp_list["traces"]
        check(len(otlp_traces) == 4, "four OTLP spans are persisted with source=otlp")
        by_span = {t["span_id"]: t for t in otlp_traces}
        s_root = by_span.get("00f067aa0ba902b7")
        s_llm = by_span.get("b7ad6b7169203331")
        s_tool = by_span.get("a1b2c3d4e5f60718")
        s_fetch = by_span.get("9f8e7d6c5b4a3210")
        check(all(x is not None for x in (s_root, s_llm, s_tool, s_fetch)), "OTLP spans expose span_id and otel_trace_id fields")
        check(s_root["otel_trace_id"] == otel_trace_id and s_root["span_name"] == "agent.run" and s_root["span_kind"] == "internal", "OTLP span metadata is extracted")
        check(s_root["cost_usd"] == "0.007250" and s_root["cost_micro_usd"] == 7250, "OTLP root gpt-4o exact decimal cost is 0.007250")
        check(s_llm["model"] == "gpt-4o-mini" and s_llm["cost_usd"] == "0.000285" and s_llm["cost_micro_usd"] == 285, "OTLP OpenInference llm.* attrs compute exact gpt-4o-mini cost")
        check(s_tool["model"] == "claude-sonnet-4-5" and s_tool["provider"] == "anthropic" and s_tool["cost_usd"] == "0.010500", "OTLP gen_ai.* attrs compute exact claude-sonnet-4-5 cost")
        check(s_fetch["cost_usd"] == "0.000045" and s_fetch["cost_micro_usd"] == 45, "OTLP parallel tool span exact cost is 0.000045")
        check(s_root["input_tokens"] == 1000 and s_root["output_tokens"] == 500 and s_root["cached_tokens"] == 200, "OTLP token and cache counts parsed")
        check(s_root["parent_span_id"] == "" and s_llm["parent_span_id"] == "00f067aa0ba902b7" and s_tool["parent_span_id"] == "b7ad6b7169203331", "OTLP parent/child span links are stored")
        check(s_root["start_ms"] == base_ms and s_root["end_ms"] == base_ms + 1200 and s_root["latency_ms"] == 1200, "OTLP millisecond start/end timing is exact")
        check("[REDACTED]" in s_root["request_body"] and otlp_secret not in s_root["request_body"], "OTLP root prompt is redacted")
        check("[REDACTED]" in s_llm["request_body"] and otlp_secret not in s_llm["request_body"], "OTLP OpenInference input.value is redacted")
        check(s_llm["ttft_ms"] == 150, "OTLP TTFT attribute is captured for waterfall markers")
        check(s_root["source"] == "otlp" and s_llm["source"] == "otlp", "OTLP traces are tagged source=otlp")
        for f in tmpdir.glob("traces.db*"):
            check(otlp_secret.encode() not in f.read_bytes(), f"OTLP secret absent from {f.name}")

        wf_status, wf_list, wf_list_raw = get_json(port, "/api/waterfalls")
        check(wf_status == 200 and "waterfalls" in wf_list, "GET /api/waterfalls returns grouped waterfalls")
        wf = next((w for w in wf_list["waterfalls"] if w.get("otel_trace_id") == otel_trace_id), None)
        check(wf is not None, "OTLP trace appears in the waterfall list")
        check(wf["trace_key"] == f"otel:{otel_trace_id}" and wf["span_count"] == 4, "waterfall summary reports span count and trace key")
        check(wf["root_span"] == "agent.run" and wf["root_trace_id"] == s_root["id"], "waterfall summary identifies the root span")
        check(wf["total_cost_micro_usd"] == 18080 and wf["total_cost_usd"] == "0.018080", "waterfall summary sums exact USD costs")
        check(wf["total_duration_ms"] == 1200 and wf["error"] is False, "waterfall summary reports total duration and error badge")
        lineage_wf = next((w for w in wf_list["waterfalls"] if w.get("trace_key") == f"trace:{t_openai['id']}"), None)
        check(lineage_wf is not None and lineage_wf["span_count"] >= 2, "parent_trace_id replay lineage is grouped as a waterfall")

        wfd_status, wfd, wfd_raw = get_json(port, f"/api/waterfalls/{otel_trace_id}")
        check(wfd_status == 200 and wfd["span_count"] == 4 and len(wfd["spans"]) == 4, "GET /api/waterfalls/:trace_key returns ordered spans")
        spans = wfd["spans"]
        check([sp["name"] for sp in spans] == ["agent.run", "llm.chat", "tool.search", "tool.fetch"], "waterfall spans are ordered by start time")
        check([sp["depth"] for sp in spans] == [0, 1, 2, 1], "waterfall depths reflect parent/child hierarchy")
        check([sp["parent_index"] for sp in spans] == [-1, 0, 1, 0], "waterfall parent indices match span parents")
        check([sp["start_offset_ms"] for sp in spans] == [0, 100, 500, 900], "waterfall relative start offsets are accurate")
        check([sp["duration_ms"] for sp in spans] == [1200, 400, 350, 200], "waterfall span durations are accurate")
        check(spans[0]["child_count"] == 2 and spans[1]["child_count"] == 1 and spans[1]["ttft_ms"] == 150, "waterfall child counts and TTFT markers are exposed")
        check(spans[0]["cost_usd"] == "0.007250" and spans[1]["cost_usd"] == "0.000285" and spans[2]["cost_usd"] == "0.010500" and spans[3]["cost_usd"] == "0.000045", "waterfall spans carry exact per-span USD costs")
        check(spans[0]["request_body"].startswith("agent root prompt") and "[REDACTED]" in spans[0]["request_body"], "waterfall payloads are redacted")
        check(otlp_secret not in wfd_raw and otlp_secret not in wf_list_raw, "waterfall API responses contain no secrets")
        wfd_alias_status, _, _ = http_request(port, "GET", f"/api/waterfalls/otel:{otel_trace_id}")
        check(wfd_alias_status == 200, "GET /api/waterfalls/otel:<traceId> accepts the prefixed key")

        # Built-in MCP stdio server
        mcp_out_raw = []
        mcp_proc = subprocess.Popen(
            [str(BINARY), "mcp", "--db", str(db_path)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE, cwd=str(ROOT),
        )

        def mcp_send(obj, expect_response=True):
            mcp_proc.stdin.write((json.dumps(obj) + "\n").encode("utf-8"))
            mcp_proc.stdin.flush()
            if not expect_response:
                return None
            ready, _, _ = select.select([mcp_proc.stdout], [], [], 6.0)
            if not ready:
                raise AssertionError(f"MCP server timed out answering {obj.get('method')}")
            line = mcp_proc.stdout.readline()
            if not line:
                raise AssertionError("MCP server closed stdout unexpectedly")
            text = line.decode("utf-8")
            mcp_out_raw.append(text)
            return json.loads(text)

        def mcp_tool(rid, name, args):
            resp = mcp_send({"jsonrpc": "2.0", "id": rid, "method": "tools/call", "params": {"name": name, "arguments": args}})
            check(resp.get("id") == rid and "result" in resp, f"MCP tools/call {name} returns a JSON-RPC result")
            text = resp["result"]["content"][0]["text"]
            return resp, json.loads(text)

        init_resp = mcp_send({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}})
        check(init_resp.get("jsonrpc") == "2.0" and init_resp["result"]["serverInfo"]["name"] == "tracecask", "MCP initialize returns serverInfo tracecask")
        check(init_resp["result"]["protocolVersion"] == "2024-11-05" and "tools" in init_resp["result"]["capabilities"], "MCP initialize advertises tool capability")
        mcp_send({"jsonrpc": "2.0", "method": "notifications/initialized"}, expect_response=False)
        tools_resp = mcp_send({"jsonrpc": "2.0", "id": 2, "method": "tools/list"})
        tools_resp2 = mcp_send({"jsonrpc": "2.0", "id": 3, "method": "tools/list"})
        check(tools_resp.get("id") == 2 and tools_resp2.get("id") == 3, "MCP notifications produce no extra stdout lines")
        tool_names = [t["name"] for t in tools_resp["result"]["tools"]]
        check(sorted(tool_names) == sorted(["get_spend_summary", "search_traces", "inspect_trace", "get_slowest_calls", "set_budget_cap"]), "MCP tools/list exposes all five tools")

        _, spend = mcp_tool(4, "get_spend_summary", {})
        check(spend["total_requests"] == 13, "MCP get_spend_summary reports the exact request count")
        check(spend["total_cost_micro_usd"] > 0 and spend["total_cost_usd"].startswith("0."), "MCP get_spend_summary reports exact total cost")
        check("budget" in spend and "models" in spend and "providers" in spend, "MCP get_spend_summary includes budget and breakdowns")
        check(len(spend["models"]) >= 3, "MCP get_spend_summary lists per-model breakdown")

        _, search = mcp_tool(5, "search_traces", {"query": "alpha", "limit": 5})
        check(search["matched"] >= 1 and len(search["hits"]) >= 1, "MCP search_traces returns ranked hits")
        hit_texts = [json.dumps(h) for h in search["hits"]]
        check(any("[REDACTED]" in h["snippet"] for h in search["hits"]) or any("[REDACTED]" in t for t in hit_texts), "MCP search_traces snippets are redacted")
        check(all(otlp_secret not in t for t in hit_texts), "MCP search_traces never leaks secrets")

        _, inspected = mcp_tool(6, "inspect_trace", {"id": s_root["id"]})
        check(inspected["id"] == s_root["id"] and inspected["otel_trace_id"] == otel_trace_id, "MCP inspect_trace returns the requested trace")
        check("[REDACTED]" in inspected["request_body"] and otlp_secret not in json.dumps(inspected), "MCP inspect_trace payload is redacted")

        _, inspected_wf = mcp_tool(7, "inspect_trace", {"otel_trace_id": otel_trace_id})
        check(inspected_wf["span_count"] == 4 and [sp["depth"] for sp in inspected_wf["spans"]] == [0, 1, 2, 1], "MCP inspect_trace returns the full waterfall by OTLP trace id")
        check(otlp_secret not in json.dumps(inspected_wf), "MCP inspect_trace waterfall contains no secrets")

        _, slowest = mcp_tool(8, "get_slowest_calls", {"limit": 3, "metric": "latency"})
        check(len(slowest["calls"]) == 3 and slowest["metric"] == "latency", "MCP get_slowest_calls respects limit and metric")
        latencies = [c["latency_ms"] for c in slowest["calls"]]
        check(latencies == sorted(latencies, reverse=True) and latencies[0] >= 1000, "MCP get_slowest_calls sorts by latency descending")
        check(all("cost_usd" in c and "model" in c for c in slowest["calls"]), "MCP get_slowest_calls includes exact cost and model")

        _, budget_on = mcp_tool(9, "set_budget_cap", {"daily_budget_usd": 25.5})
        check(budget_on["enabled"] is True and budget_on["daily_budget_usd"] == "25.500000", "MCP set_budget_cap arms the daily cap")
        _, budget_http, _ = get_json(port, "/api/budget")
        check(budget_http["enabled"] is True and budget_http["daily_budget_usd"] == "25.500000", "MCP set_budget_cap persists to SQLite")
        _, budget_off = mcp_tool(10, "set_budget_cap", {"daily_budget_usd": 0})
        check(budget_off["enabled"] is False, "MCP set_budget_cap with 0 disables the guardrail")
        status, _, _ = http_request(port, "POST", "/api/budget", json_bytes({"daily_budget_usd": "10.00", "budget_enabled": False}), {"Content-Type": "application/json"})
        check(status == 200, "budget restored after MCP cap test")

        mcp_proc.stdin.close()
        mcp_rc = mcp_proc.wait(timeout=6)
        mcp_stderr = mcp_proc.stderr.read().decode("utf-8", "replace")
        check(mcp_rc == 0, f"tracecask mcp exits 0 on EOF ({mcp_rc})")
        check(mcp_stderr.strip() == "", "tracecask mcp emits no stderr diagnostics during clean tool calls")
        mcp_joined = "".join(mcp_out_raw)
        check(otlp_secret not in mcp_joined and SECRET not in mcp_joined and ANTHROPIC_SECRET not in mcp_joined, "MCP stdout contains no secrets")
        check(all(line.startswith("{") for line in mcp_joined.splitlines() if line.strip()), "MCP stdout is pure newline-delimited JSON-RPC")

        _, home_headers2, home_data2 = http_request(port, "GET", "/")
        home_text2 = home_data2.decode("utf-8", "replace")
        check("Waterfall" in home_text2 and "section-waterfall" in home_text2 and "/api/waterfalls" in home_text2, "Web Studio serves the Waterfall tab")
        check("gantt-svg" in home_text2 and "start_offset_ms" in home_text2, "Waterfall tab renders the inline SVG Gantt timeline")
        check("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT" in home_text2 and "/v1/traces" in home_text2, "Quick Connect includes the OTLP endpoint snippet")
        check("claude mcp add tracecask -- tracecask mcp" in home_text2, "Quick Connect includes the MCP setup snippet")
        check("script src=\"http" not in home_text2 and "href=\"http" not in home_text2, "Waterfall Studio keeps zero external CDN dependencies")

        # ===== Milestone 4: export, tail, packaging, installers =====
        exp = subprocess.run(
            [str(BINARY), "export", "--db", str(db_path), "--format", "jsonl"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=30,
        )
        check(exp.returncode == 0, f"tracecask export --format jsonl exits 0 ({exp.stderr.strip()})")
        exp_lines = [ln for ln in exp.stdout.splitlines() if ln.strip()]
        check(len(exp_lines) >= 13, "export jsonl emits one line per stored trace")
        exp_objs = [json.loads(ln) for ln in exp_lines]
        check(all("cost_usd" in o and "request_body" in o and "provider" in o for o in exp_objs), "export jsonl lines are full trace objects")
        exp_gpt4o = next((o for o in exp_objs if o["model"] == "gpt-4o" and o["provider"] == "openai"), None)
        check(exp_gpt4o is not None and exp_gpt4o["cost_usd"] == "0.007250" and exp_gpt4o["cost_micro_usd"] == 7250, "export jsonl keeps exact decimal costs")
        check("[REDACTED]" in exp_gpt4o["request_body"], "export jsonl preserves redacted payloads")
        for secret in (SECRET, ANTHROPIC_SECRET, otlp_secret, "[redacted]"):
            check(secret not in exp.stdout, f"export jsonl never exposes secrets ({secret[:8]}…)")

        exp_filter = subprocess.run(
            [str(BINARY), "export", "--db", str(db_path), "--format", "jsonl", "--provider", "anthropic", "--limit", "2"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=30,
        )
        filter_objs = [json.loads(ln) for ln in exp_filter.stdout.splitlines() if ln.strip()]
        check(exp_filter.returncode == 0 and len(filter_objs) == 2 and all(o["provider"] == "anthropic" for o in filter_objs), "export honors --provider and --limit filters")
        exp_model = subprocess.run(
            [str(BINARY), "export", "--db", str(db_path), "--model", "gpt-4o-mini", "--source", "otlp"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=30,
        )
        model_objs = [json.loads(ln) for ln in exp_model.stdout.splitlines() if ln.strip()]
        check(exp_model.returncode == 0 and len(model_objs) >= 1 and all(o["model"] == "gpt-4o-mini" and o["source"] == "otlp" for o in model_objs), "export honors --model and --source filters")

        exp_csv = subprocess.run(
            [str(BINARY), "export", "--db", str(db_path), "--format", "csv"],
            capture_output=True, text=True, cwd=str(ROOT), timeout=30,
        )
        check(exp_csv.returncode == 0, f"tracecask export --format csv exits 0 ({exp_csv.stderr.strip()})")
        csv_rows = list(csv.reader(exp_csv.stdout.splitlines()))
        expected_header = ["id", "created_at_ms", "provider", "model", "endpoint", "method", "status_code", "is_stream",
                           "ttft_ms", "latency_ms", "input_tokens", "output_tokens", "cached_tokens", "cost_micro_usd",
                           "cost_usd", "session_id", "source", "parent_trace_id", "otel_trace_id", "span_id",
                           "span_name", "error_message", "request_body", "response_body"]
        check(len(csv_rows) == len(exp_objs) + 1 and csv_rows[0] == expected_header, "export csv header and row count match the store")
        cost_col = expected_header.index("cost_usd")
        model_col = expected_header.index("model")
        body_col = expected_header.index("request_body")
        csv_gpt4o = next((r for r in csv_rows[1:] if r[model_col] == "gpt-4o" and r[cost_col] == "0.007250"), None)
        check(csv_gpt4o is not None and csv_gpt4o[expected_header.index("cost_micro_usd")] == "7250", "export csv preserves exact decimal costs")
        check("[REDACTED]" in csv_gpt4o[body_col], "export csv preserves redacted payloads")
        check(all(len(r) == len(expected_header) for r in csv_rows[1:]), "export csv rows parse back to the exact column count")
        for secret in (SECRET, ANTHROPIC_SECRET, otlp_secret, "[redacted]"):
            check(secret not in exp_csv.stdout, f"export csv never exposes secrets ({secret[:8]}…)")
        exp_csv_parse = next((r for r in csv_rows[1:] if r[model_col] == "gpt-4o"), None)
        check('"' in exp_csv.stdout and "\n" in exp_csv.stdout.replace("\r", ""), "export csv quotes multi-line payload fields")

        exp_out_path = tmpdir / "export-out.jsonl"
        exp_out = subprocess.run(
            [str(BINARY), "export", "--db", str(db_path), "--format", "jsonl", "--limit", "1", "--out", str(exp_out_path)],
            capture_output=True, text=True, cwd=str(ROOT), timeout=30,
        )
        out_lines = [ln for ln in exp_out_path.read_text(encoding="utf-8").splitlines() if ln.strip()] if exp_out_path.exists() else []
        check(exp_out.returncode == 0 and len(out_lines) == 1 and exp_out.stdout == "", "export --out writes to a file with --limit 1")

        # tail --db live follow with deterministic exit
        tail_db_proc = subprocess.Popen(
            [str(BINARY), "tail", "--db", str(db_path), "--count", "1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(ROOT),
        )
        time.sleep(0.5)
        demo_status4, _, _ = http_request(port, "POST", "/api/demo-trace", b"{}", {"Content-Type": "application/json"})
        check(demo_status4 == 201, "demo trace created for tail --db")
        try:
            tail_out, tail_err = tail_db_proc.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            tail_db_proc.kill()
            tail_out, tail_err = tail_db_proc.communicate()
        tail_lines = [ln for ln in tail_out.splitlines() if ln.strip()]
        check(tail_db_proc.returncode == 0, f"tracecask tail --db --count 1 exits 0 ({tail_err.strip()})")
        check(len(tail_lines) == 1, "tail --db --count 1 prints exactly one live line")
        check("demo/gpt-4o-mini" in tail_lines[0] and "status=200" in tail_lines[0] and "cost=$0." in tail_lines[0], "tail line shows provider/model status and exact USD cost")
        check("ttft=" in tail_lines[0] and "latency=" in tail_lines[0] and "tokens=" in tail_lines[0], "tail line shows TTFT latency and tokens")

        # tail --url live follow over HTTP polling with deterministic exit
        tail_url_proc = subprocess.Popen(
            [str(BINARY), "tail", "--url", f"http://127.0.0.1:{port}", "--count", "1"],
            stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True, cwd=str(ROOT),
        )
        time.sleep(0.7)
        demo_status4b, _, _ = http_request(port, "POST", "/api/demo-trace", b"{}", {"Content-Type": "application/json"})
        check(demo_status4b == 201, "demo trace created for tail --url")
        try:
            tail_out2, tail_err2 = tail_url_proc.communicate(timeout=8)
        except subprocess.TimeoutExpired:
            tail_url_proc.kill()
            tail_out2, tail_err2 = tail_url_proc.communicate()
        tail_lines2 = [ln for ln in tail_out2.splitlines() if ln.strip()]
        check(tail_url_proc.returncode == 0, f"tracecask tail --url --count 1 exits 0 ({tail_err2.strip()})")
        check(len(tail_lines2) == 1 and "demo/gpt-4o-mini" in tail_lines2[0], "tail --url follows the HTTP API and prints the live trace")

        # Packaging, checksums, and one-click installer against a local HTTP server
        for script in ("install.sh", "scripts/package-release.sh"):
            syn = subprocess.run(["sh", "-n", script], capture_output=True, text=True, cwd=str(ROOT))
            check(syn.returncode == 0, f"sh -n {script} passes")

        pkg = subprocess.run(["sh", "scripts/package-release.sh"], capture_output=True, text=True, cwd=str(ROOT), timeout=240)
        check(pkg.returncode == 0, f"scripts/package-release.sh exits 0 ({pkg.stderr.strip()[-300:]})")
        version = "0.4.0"
        dist_dir = ROOT / "dist"
        archive = dist_dir / f"tracecask-{version}-linux-x86_64.tar.gz"
        sums_path = dist_dir / "SHA256SUMS.txt"
        check(archive.exists() and sums_path.exists(), "package-release.sh produces the tarball and SHA256SUMS.txt")
        sums_lines = [ln for ln in sums_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
        sum_entry = next((ln for ln in sums_lines if ln.split()[1] == archive.name), None)
        actual_sha = hashlib.sha256(archive.read_bytes()).hexdigest()
        check(sum_entry is not None and sum_entry.split()[0] == actual_sha, "SHA256SUMS.txt matches the release tarball hash")
        tar_listing = subprocess.run(["tar", "-tzf", str(archive)], capture_output=True, text=True).stdout.split()
        check("tracecask" in tar_listing, "release tarball contains the tracecask binary")

        class QuietHandler(SimpleHTTPRequestHandler):
            def log_message(self, fmt, *args):
                return

        dist_port = free_port()
        handler = functools.partial(QuietHandler, directory=str(dist_dir))
        dist_server = ThreadingHTTPServer(("127.0.0.1", dist_port), handler)
        threading.Thread(target=dist_server.serve_forever, daemon=True).start()
        tampered_port = free_port()
        tampered_server = None
        try:
            install_env = dict(os.environ)
            install_env["TRACECASK_RELEASE_BASE_URL"] = f"http://127.0.0.1:{dist_port}"
            install_env["TRACECASK_INSTALL_DIR"] = str(tmpdir / "install-bin")
            install_env["TRACECASK_VERSION"] = version
            inst = subprocess.run(["sh", "install.sh"], capture_output=True, text=True, cwd=str(ROOT), env=install_env, timeout=90)
            check(inst.returncode == 0, f"install.sh verifies SHA-256 and installs ({inst.stderr.strip()[-300:]})")
            installed_bin = tmpdir / "install-bin" / "tracecask"
            _dbg_dir = tmpdir / "install-bin"
            _dbg = {
                "stdout": inst.stdout[-800:],
                "stderr": inst.stderr[-800:],
                "dir_exists": _dbg_dir.exists(),
                "dir_listing": sorted(p.name for p in _dbg_dir.iterdir()) if _dbg_dir.exists() else None,
                "bin_exists": installed_bin.exists(),
                "bin_mode": oct(installed_bin.stat().st_mode) if installed_bin.exists() else None,
                "home_local_bin": sorted(p.name for p in (pathlib.Path.home() / ".local" / "bin").iterdir()) if (pathlib.Path.home() / ".local" / "bin").exists() else None,
                "tmpdir": str(tmpdir),
            }
            print("INSTALL DEBUG", json.dumps(_dbg), flush=True)
            check(installed_bin.exists() and os.access(installed_bin, os.X_OK), "install.sh installs an executable tracecask binary")
            inst_ver = subprocess.run([str(installed_bin), "version"], capture_output=True, text=True, timeout=15)
            check(inst_ver.returncode == 0 and inst_ver.stdout.strip() == f"tracecask {version}", "installed binary passes tracecask version")
            check("verified" in inst.stdout.lower() and actual_sha in inst.stdout, "install.sh reports the verified checksum")

            tampered_dir = tmpdir / "tampered-dist"
            shutil.copytree(dist_dir, tampered_dir)
            tampered_sums = tampered_dir / "SHA256SUMS.txt"
            rewritten = []
            for ln in sums_lines:
                parts = ln.split()
                if len(parts) >= 2 and parts[1] == archive.name:
                    rewritten.append("0" * 64 + "  " + archive.name)
                else:
                    rewritten.append(ln)
            tampered_sums.write_text("\n".join(rewritten) + "\n", encoding="utf-8")
            tampered_handler = functools.partial(QuietHandler, directory=str(tampered_dir))
            tampered_server = ThreadingHTTPServer(("127.0.0.1", tampered_port), tampered_handler)
            threading.Thread(target=tampered_server.serve_forever, daemon=True).start()
            tampered_env = dict(install_env)
            tampered_env["TRACECASK_RELEASE_BASE_URL"] = f"http://127.0.0.1:{tampered_port}"
            tampered_env["TRACECASK_INSTALL_DIR"] = str(tmpdir / "tampered-install")
            tampered = subprocess.run(["sh", "install.sh"], capture_output=True, text=True, cwd=str(ROOT), env=tampered_env, timeout=90)
            check(tampered.returncode != 0, "install.sh rejects a tampered checksum with a non-zero exit")
            check("mismatch" in (tampered.stderr + tampered.stdout).lower(), "install.sh reports the SHA-256 mismatch")
            check(not (tmpdir / "tampered-install" / "tracecask").exists(), "tampered install leaves no binary behind")
        finally:
            dist_server.shutdown()
            dist_server.server_close()
            if tampered_server is not None:
                tampered_server.shutdown()
                tampered_server.server_close()

        # Idle footprint
        time.sleep(1.0)
        size_mb = BINARY.stat().st_size / (1024 * 1024)
        idle_rss = rss_mb(proc.pid)
        check(idle_rss > 0, "idle RSS measured from /proc")

        _, final_list, _ = get_json(port, "/api/traces?limit=100")
        print("\n=== E2E SUMMARY ===")
        print(f"binary_size_mb : {size_mb:.2f}")
        print(f"idle_rss_mb    : {idle_rss:.2f}")
        print(f"traces         : {len(final_list['traces'])}")
        print(f"total_cost_usd : {stats['total_cost_usd']} (before demo/blocked/M2)")
        print(f"m1_traces_after_demo_block : {len(listing2['traces'])}")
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
