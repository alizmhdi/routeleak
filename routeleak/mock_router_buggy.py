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
# MODE=buggy      : the default, exhibits every bug class (see module docstring).
# MODE=salt_aware : faithfully emulates this repo's salt-aware router patch
#                   (router-patch/, cache_namespace.rs): the routing text is
#                   prefixed with a digest of (extra_key, cache_salt) so salted
#                   tenants stop co-locating -- BUT, exactly like the real patch,
#                   the digest ignores lora_path, image content and
#                   chat_template_kwargs, so those still co-locate. It also keeps
#                   cache_salt and does not leak credentials, to isolate routing.
MODE = os.environ.get("MODE", "buggy")


def _image_digest(body):
    """Stable digest of non-text (image/audio) content parts in chat messages,
    plus /generate image_data -- the parts a text-only routing key drops."""
    blobs = []
    for m in body.get("messages", []) if isinstance(body.get("messages"), list) else []:
        c = m.get("content") if isinstance(m, dict) else None
        if isinstance(c, list):
            for p in c:
                if isinstance(p, dict) and p.get("type") != "text":
                    blobs.append(json.dumps(p, sort_keys=True))
    if body.get("image_data") is not None:
        blobs.append(json.dumps(body["image_data"], sort_keys=True))
    return "".join(blobs)


def _namespace(body, fixed=False):
    """Digest over the length-prefixed routing-namespace fields; empty => unset.

    salt_aware (fixed=False): (extra_key, cache_salt) -- mirrors this repo's patch
        (router-patch/cache_namespace.rs). Ignores lora/image/template -> they leak.
    salt_aware_fixed (fixed=True): also folds in lora_path, chat_template_kwargs and
        a digest of image content, so requests the engine treats as distinct stop
        co-locating. This is the fix ported to the real router below.
    """
    fields = [body.get("extra_key") or "", body.get("cache_salt") or ""]
    if fixed:
        fields.append(body.get("lora_path") or "")
        ct = body.get("chat_template_kwargs")
        fields.append(json.dumps(ct, sort_keys=True) if ct else "")
        fields.append(_image_digest(body))
    if not any(fields):
        return ""  # unsalted traffic keeps shared affinity, as in the patch
    h = hashlib.blake2b(digest_size=16)
    for part in fields:
        h.update(bytes([1 if part else 0]))
        h.update(len(part).to_bytes(8, "little"))
        h.update(part.encode())
    return "\x00" + h.hexdigest() + "\x00"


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

        if MODE in ("salt_aware", "salt_aware_fixed"):
            # Routing text is namespaced; salt_aware mirrors the patch (salt+extra_key),
            # salt_aware_fixed also covers lora_path/image/chat_template_kwargs.
            backend = self._pick(
                _namespace(body, fixed=(MODE == "salt_aware_fixed"))
                + _route_text(self.path, body))
            out = raw  # keep salt, forward body unchanged
            fwd = {"Content-Type": "application/json", "Content-Length": str(len(out))}
            # only the standard, non-sensitive headers forwarded (no cred leak)
            for h in ("x-request-id", "traceparent"):
                if self.headers.get(h) is not None:
                    fwd[h] = self.headers.get(h)
        else:
            # BUG: client routing header wins over everything (client-controlled placement)
            rk = self.headers.get("x-smg-routing-key")
            if rk:
                backend = self._pick("hdr:" + rk)
            else:
                backend = self._pick(_route_text(self.path, body))  # BUG: text-only routing

            # BUG: drop cache_salt on chat; forward raw otherwise (duplicate keys survive)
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
