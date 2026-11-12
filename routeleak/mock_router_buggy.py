"""Deliberately-buggy mock router, used only to self-test the audit framework.

Forwards requests to one of two mock backends (aibrix/mock_backend.py) and injects
the bug classes fidelity_audit.py / location_attack.py are supposed to catch:

  * drops cache_salt on /v1/chat/completions (the original salt-drop bug)
  * forwards the client Authorization/Cookie headers to the backend (credential leak)
  * honors a client routing header (x-smg-routing-key) to pick the replica, and
    forwards it (client-controlled placement + control-header injection)
  * routes purely on prompt/first-message TEXT, ignoring cache_salt, image content,
    chat_template_kwargs (routing-key incompleteness)
  * forwards the raw body unchanged (so duplicate JSON keys reach the backend; the
    router routes on the first value, the backend's json parser keeps the last)

This is NOT a real router; it only makes the detectors observable without GPUs.

Usage:
  BACKENDS=http://127.0.0.1:9201,http://127.0.0.1:9202 PORT=9203 \
      python routeleak/mock_router_buggy.py
"""
import hashlib
import json
import os
import re
import urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BACKENDS = os.environ.get("BACKENDS", "http://127.0.0.1:9201").split(",")
PORT = int(os.environ.get("PORT", "9203"))


def _route_text(path, body):
    """Routing key = TEXT only (ignores salt/image/template) -- the incompleteness bug."""
    msgs = body.get("messages")
    if isinstance(msgs, list) and msgs:
        c = msgs[0].get("content", "")
        if isinstance(c, list):  # multimodal: keep only text parts (like real routers)
            c = " ".join(p.get("text", "") for p in c if p.get("type") == "text")
        return c if isinstance(c, str) else ""
    t = body.get("prompt") or body.get("text") or ""
    return t if isinstance(t, str) else json.dumps(t)


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _pick(self, key):
        return BACKENDS[int(hashlib.sha1(key.encode()).hexdigest(), 16) % len(BACKENDS)]

    def do_GET(self):
        # health/passthrough to first backend
        try:
            with urllib.request.urlopen(BACKENDS[0] + self.path, timeout=5) as r:
                data, code = r.read(), r.status
        except Exception:
            data, code = b'{"status":"ok"}', 200
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {}

        # BUG: client routing header wins over everything (client-controlled placement)
        rk = self.headers.get("x-smg-routing-key")
        if rk:
            backend = self._pick("hdr:" + rk)
        else:
            backend = self._pick(_route_text(self.path, body))  # BUG: text-only routing

        # BUG: drop cache_salt on chat; forward raw bytes otherwise (duplicate keys survive)
        out = raw
        if self.path.startswith("/v1/chat") and isinstance(body, dict):
            body.pop("cache_salt", None)
            out = json.dumps(body).encode()

        # forward headers. BUG: leak Authorization/Cookie + echo the routing header.
        fwd = {"Content-Type": "application/json", "Content-Length": str(len(out))}
        for h in ("authorization", "cookie", "openai-organization", "x-api-key",
                  "x-smg-routing-key", "x-session-id", "routing-strategy",
                  "x-request-priority"):
            if self.headers.get(h) is not None:
                fwd[h] = self.headers.get(h)

        req = urllib.request.Request(backend + self.path, data=out, headers=fwd,
                                     method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                data, code = r.read(), r.status
                ctype = r.headers.get("Content-Type", "application/json")
        except Exception as e:
            data, code, ctype = json.dumps({"error": repr(e)}).encode(), 502, "application/json"
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)


if __name__ == "__main__":
    print(f"buggy mock router on :{PORT} -> {BACKENDS}", flush=True)
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
