"""A tiny stand-in for the Ysaere API.

Reproduces the response *envelopes* the real server sends — including the
details that are easy to get wrong: `provenance` is a sibling of `data`, not a
child; swarm submits answer 202 with `run_id`; sync micro-SKUs answer 200 with
no `run_id` at all.
"""
from __future__ import annotations

import json
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any, Dict, List

STATE: Dict[str, Any] = {
    "requests": [],          # (method, path, headers, body)
    "poll_count": 0,
    "polls_until_done": 2,
    "fail_times": 0,         # how many 503s to emit before succeeding
    "fail_seen": 0,
    "mode": {},              # path -> forced behaviour
}


def reset(**kw: Any) -> None:
    STATE["requests"] = []
    STATE["poll_count"] = 0
    STATE["polls_until_done"] = kw.get("polls_until_done", 2)
    STATE["fail_times"] = kw.get("fail_times", 0)
    STATE["fail_seen"] = 0
    STATE["mode"] = kw.get("mode", {})


RUN_ID = "3f9d0c2e-0000-4000-8000-abcdef123456"

COMPLETED_REPORT = {
    "data": {
        "run_id": RUN_ID,
        "status": "completed",
        "swarm_type": "DD",
        "target": "Acme Corp",
        "report": {
            "schema_version": "1.0",
            "sections": [
                {
                    "section_id": "executive_summary",
                    "title": "Executive Summary",
                    "narrative": "Acme is a going concern with concentrated revenue.",
                    "confidence": 0.82,
                    "data_sources": [{"kind": "web", "url": "https://sec.gov/x", "title": "10-K"}],
                },
                {
                    "section_id": "financials",
                    "title": "Financials",
                    "narrative": "Revenue grew 14% year over year.",
                    "confidence": 0.77,
                    "data_sources": [],
                },
            ],
        },
        "quality_score": 0.88,
        "created_at": "2026-08-02T00:00:00Z",
        "completed_at": "2026-08-02T00:19:45Z",
    },
    # Sibling of `data` — this placement is the thing under test.
    "provenance": {
        "verified": True,
        "agents": ["dd_financial_analyst", "dd_report_compiler"],
        "content_hashes": {"executive_summary": "v2:sha512:aaaa"},
        "sources": [{"kind": "web", "url": "https://sec.gov/x"}],
    },
}


class Handler(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def log_message(self, *a: Any) -> None:  # silence
        pass

    # ── helpers ──────────────────────────────────────────────────────────────
    def _send(self, status: int, payload: Any, headers: Dict[str, str] = None) -> None:
        body = json.dumps(payload).encode()
        self.send_response(status)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        for k, v in (headers or {}).items():
            self.send_header(k, v)
        self.end_headers()
        self.wfile.write(body)

    def _record(self, method: str) -> Any:
        length = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(length) if length else b""
        try:
            body = json.loads(raw) if raw else None
        except Exception:
            body = raw.decode("utf8", "replace")
        STATE["requests"].append((method, self.path, dict(self.headers), body))
        return body

    # ── routes ───────────────────────────────────────────────────────────────
    def do_GET(self) -> None:
        self._record("GET")
        path = self.path

        if path.startswith("/v1/reports/") and path.endswith("/provenance"):
            self._send(200, {"data": {"run_id": RUN_ID, "provenance_chain": [{"agent_name": "a"}]}})
            return
        if path.startswith("/v1/reports/") and path.endswith("/trust-receipt"):
            self._send(200, {"data": {"run_id": RUN_ID, "signature": "sig_abc"}})
            return
        if path.startswith("/v1/reports/"):
            STATE["poll_count"] += 1
            if STATE["poll_count"] < STATE["polls_until_done"]:
                self._send(200, {"data": {"run_id": RUN_ID, "status": "running",
                                          "swarm_type": "DD"}})
            else:
                self._send(200, COMPLETED_REPORT)
            return
        if path == "/v1/account/balance":
            if not self.headers.get("Authorization"):
                self._send(401, {"error": {"code": "UNAUTHORIZED", "message": "missing bearer"}})
                return
            self._send(200, {"data": {"balance": 1250}})
            return
        if path == "/v1/account/usage":
            self._send(200, {"data": {"calls": 4}})
            return
        if path == "/v1/pricing":
            self._send(200, {"data": {"credit_usd": 0.10}})
            return
        if path.startswith("/v1/verify/"):
            self._send(200, {"data": {"verified": True, "run_id": RUN_ID,
                                      "independently_verifiable": True,
                                      "signing_kid": "trust-key-fixture"}})
            return
        if path == "/v1/webhooks":
            self._send(200, {"data": {"webhooks": []}})
            return
        self._send(404, {"error": {"code": "NOT_FOUND", "message": "no route"}})

    def do_DELETE(self) -> None:
        self._record("DELETE")
        self._send(200, {"data": {"deleted": True}})

    def do_POST(self) -> None:
        body = self._record("POST")
        path = self.path
        forced = STATE["mode"].get(path)

        if forced == "402_credits":
            self._send(402, {"error": {
                "code": "INSUFFICIENT_CREDITS",
                "message": "Not enough credits",
                "required": 200, "balance": 12,
                "topup_url": "https://app.ysaere.com/billing",
            }})
            return
        if forced == "402_x402":
            self._send(402, {"error": {
                "code": "PAYMENT_REQUIRED",
                "machine_code": "x402_payment_required",
                "message": "Pay on rail or top up",
                "x402": {
                    "scheme": "exact", "network": "base", "asset": "USDC",
                    "pay_to": "0xabc", "max_amount_required": "20000000",
                    "resource": "/v1/intel/dd-report", "resource_hash": "h",
                    "facilitator": "coinbase", "expires_at": "2026-08-02T01:00:00Z",
                    "credits_required": 200,
                },
                "credits_alternative": {"required": 200, "balance": 12,
                                        "topup_url": "https://app.ysaere.com/billing"},
            }})
            return
        if forced == "501":
            self._send(501, {"error": {"code": "NOT_IMPLEMENTED", "message": "not wired"}})
            return
        if forced == "503_then_ok" and STATE["fail_seen"] < STATE["fail_times"]:
            STATE["fail_seen"] += 1
            self._send(503, {"error": {"code": "UNAVAILABLE", "message": "try again"}},
                       {"Retry-After": "0"})
            return

        if path == "/v1/intel/estimate":
            self._send(200, {"data": {"endpoint": (body or {}).get("endpoint"),
                                      "credits": 200, "estimated": True}})
            return

        # sync micro-SKUs — 200, payload in one response, NO run_id
        if path == "/v1/intel/classify":
            self._send(200, {"data": {"request_id": "r1",
                                      "results": [{"name": "Acme", "type": "company"}]},
                             "usage": {"credits_consumed": 10, "balance_remaining": 140}})
            return
        if path == "/v1/intel/quick-brief":
            self._send(200, {"data": {"request_id": "r2", "brief": {"summary": "short"}},
                             "usage": {"credits_consumed": 20}})
            return
        if path == "/v1/intel/sourced-brief":
            self._send(200, {"data": {"request_id": "r3",
                                      "brief": {"summary": "s", "citations": [{"url": "u"}],
                                                "coverage": "adequate"}},
                             "usage": {"credits_consumed": 40}})
            return
        if path == "/v1/intel/vault-search":
            self._send(200, {"data": {"request_id": "r4", "hits": [{"chunk_index": 3}]},
                             "usage": {"credits_consumed": 5}})
            return

        if path == "/v1/webhooks":
            self._send(201, {"data": {"id": "wh_1"}})
            return

        # swarm submits — 202 + run_id
        if path.startswith("/v1/intel/"):
            self._send(202, {
                "data": {
                    "run_id": RUN_ID, "status": "queued",
                    "endpoint": path.split("/v1/intel/")[1],
                    "swarm_type": "DD", "estimated_time_seconds": 120,
                    "poll_url": f"/v1/reports/{RUN_ID}",
                },
                "usage": {"credits_consumed": 200, "balance_remaining": 800},
            })
            return

        self._send(404, {"error": {"code": "NOT_FOUND", "message": "no route"}})


class MockServer:
    def __init__(self) -> None:
        # Threading + daemon threads: a single-threaded server deadlocks on
        # shutdown() while a keep-alive connection is parked in read().
        ThreadingHTTPServer.daemon_threads = True
        self.httpd = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.port = self.httpd.server_address[1]
        self.thread = threading.Thread(target=self.httpd.serve_forever, daemon=True)

    def __enter__(self) -> "MockServer":
        self.thread.start()
        return self

    def __exit__(self, *exc: Any) -> None:
        self.httpd.shutdown()
        self.httpd.server_close()

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}/v1"


def posts(path_suffix: str) -> List[Any]:
    return [r for r in STATE["requests"] if r[0] == "POST" and r[1].endswith(path_suffix)]
