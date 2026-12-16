"""Mock OpenAI backend for auditing a router/gateway's request handling without GPUs.

Logs, for every inference request it receives:
  - which pod served it (HOSTNAME) -> reveals routing/co-location decisions
  - whether `cache_salt` survived the hop (__MISSING__ => the gateway dropped it)
  - a hash of the prompt text -> lets us see same-prompt requests across tenants

Returns minimal valid OpenAI responses so the gateway/client are satisfied.
Pure stdlib (no pip deps), runs on any python:3.x image.
"""
import hashlib
import json
import os
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

POD = os.environ.get("BACKEND_ID") or os.environ.get("HOSTNAME", "unknown")
PORT = int(os.environ.get("PORT", "8000"))
# Simulated inference latency so concurrent load creates queue pressure, which is
# what makes a load-aware router actually distribute across replicas.
DELAY = float(os.environ.get("MOCK_DELAY", "0"))

# In-memory audit of requests this backend received (operator-side ground truth
# for co-location measurement). Not something a black-box attacker can read.
AUDIT = []


class H(BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def _send(self, code, obj):
        b = json.dumps(obj).encode()
        self.send_response(code)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(b)))
        self.end_headers()
        self.wfile.write(b)

    def do_GET(self):
        if self.path.startswith("/v1/models"):
            self._send(200, {"object": "list",
                             "data": [{"id": "mock", "object": "model",
                                       "owned_by": "audit"}]})
        elif self.path.startswith("/get_model_info"):
            # SGLang worker health contract
            self._send(200, {"model_path": "mock", "tokenizer_path": "mock",
                             "is_generation": True, "preferred_sampling_params": None})
        elif self.path.startswith("/get_server_info"):
            self._send(200, {"version": "mock", "model_path": "mock",
                             "max_total_num_tokens": 100000})
        elif self.path.startswith("/_audit/reset"):
            AUDIT.clear()
            self._send(200, {"reset": True, "pod": POD})
        elif self.path.startswith("/_audit"):
            self._send(200, {"pod": POD, "requests": AUDIT})
        else:
            self._send(200, {"status": "ok"})

    def do_POST(self):
        n = int(self.headers.get("Content-Length") or 0)
        raw = self.rfile.read(n) if n else b""
        try:
            body = json.loads(raw or b"{}")
        except Exception:
            body = {}
        if not isinstance(body, dict):
            body = {"__non_object_body__": body}
        salt = body.get("cache_salt", "__MISSING__")
        msgs = body.get("messages")
        if isinstance(msgs, list):
            parts = []
            for m in msgs:
                if not isinstance(m, dict):
                    continue
                c = m.get("content")
                if isinstance(c, str):
                    parts.append(c)
                elif isinstance(c, list):
                    # multimodal: keep only the text parts (what prefix routers hash)
                    parts.extend(p.get("text", "") for p in c
                                 if isinstance(p, dict) and p.get("type") == "text")
            txt = " ".join(parts)
        else:
            txt = body.get("prompt") or body.get("text") or ""
            if not isinstance(txt, str):
                txt = json.dumps(txt)
        ph = (hashlib.sha1(txt.encode("utf-8", "replace")).hexdigest()[:10]
              if txt else "none")
        # Full request as received (fidelity auditing: dropped/altered/injected
        # fields and headers). Raw bytes kept as length+hash only.
        AUDIT.append({"pod": POD, "path": self.path, "cache_salt": salt,
                      "prompt_sha": ph, "body": body,
                      "headers": {k.lower(): v for k, v in self.headers.items()},
                      "raw_len": len(raw),
                      "raw_sha": hashlib.sha1(raw).hexdigest()[:10],
                      "raw_head": raw[:4096].decode("utf-8", "replace")})
        print(f"REQ pod={POD} path={self.path} model={body.get('model')!r} "
              f"cache_salt={salt!r} prompt_sha={ph} prompt_len={len(txt)}"
              .encode("ascii", "backslashreplace").decode(), flush=True)
        if DELAY:
            time.sleep(DELAY)
        is_chat = self.path.startswith("/v1/chat")
        ntok = len(txt.split())
        if body.get("stream") is True:
            # Minimal SSE stream so routers that expect event-stream are satisfied.
            delta = ({"index": 0, "delta": {"role": "assistant", "content": "ok"},
                      "finish_reason": None} if is_chat else
                     {"index": 0, "text": "ok", "finish_reason": None})
            chunk = {"id": "mock-0", "object": "chat.completion.chunk" if is_chat
                     else "text_completion", "model": body.get("model", "mock"),
                     "choices": [delta]}
            payload = (f"data: {json.dumps(chunk)}\n\n" "data: [DONE]\n\n").encode()
            self.send_response(200)
            self.send_header("Content-Type", "text/event-stream")
            self.send_header("Content-Length", str(len(payload)))
            self.end_headers()
            self.wfile.write(payload)
            return
        choice = ({"index": 0, "message": {"role": "assistant", "content": "ok"},
                   "finish_reason": "stop"} if is_chat else
                  {"index": 0, "text": "ok", "finish_reason": "stop"})
        self._send(200, {"id": "mock-0",
                         "object": "chat.completion" if is_chat else "text_completion",
                         "model": body.get("model", "mock"), "choices": [choice],
                         "usage": {"prompt_tokens": ntok, "completion_tokens": 1,
                                   "total_tokens": ntok + 1}})


if __name__ == "__main__":
    ThreadingHTTPServer(("0.0.0.0", PORT), H).serve_forever()
