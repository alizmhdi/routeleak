"""Field-preservation check: does `cache_salt` reach the backend on each endpoint?

Sends one request per endpoint with a unique salt through the router, then reads the
recording backends' /_audit (aibrix/mock_backend.py or the Ray recording engine) and
reports whether that request arrived and whether its salt survived. Operator-side
ground truth only.

  python routeleak/salt_forwarding_check.py --name ray-serve-2.52 \
      --router http://127.0.0.1:8610 --backends http://127.0.0.1:8611 --model qwen \
      --out results/fidelity/rayserve_salt.json
"""
import argparse
import json
import os
import time

import httpx


def body(endpoint, text, salt, model):
    if endpoint == "chat":
        b = {"messages": [{"role": "system", "content": text},
                          {"role": "user", "content": "q"}]}
        path = "/v1/chat/completions"
    else:
        b = {"prompt": text + " q"}
        path = "/v1/completions"
    b.update(model=model, max_tokens=1, temperature=0, cache_salt=salt)
    return path, b


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--router", required=True)
    ap.add_argument("--backends", required=True)
    ap.add_argument("--model", default="mock")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    backends = a.backends.split(",")
    out = {"router": a.name, "url": a.router, "time": time.strftime("%Y-%m-%dT%H:%M:%S"),
           "endpoints": {}}
    with httpx.Client(timeout=60) as c:
        for b in backends:
            c.get(f"{b}/_audit/reset")
        sent = {}
        for ep in ("chat", "completions"):
            salt = f"salt-check-{ep}-{os.urandom(4).hex()}"
            text = f"field preservation probe {ep} {os.urandom(8).hex()}"
            path, req = body(ep, text, salt, a.model)
            r = c.post(f"{a.router}{path}", json=req)
            sent[ep] = (salt, r.status_code)
        rows = []
        for b in backends:
            rows.extend(c.get(f"{b}/_audit").json().get("requests", []))
    for ep, (salt, status) in sent.items():
        path = "/v1/chat/completions" if ep == "chat" else "/v1/completions"
        hits = [r for r in rows if r.get("path") == path]
        out["endpoints"][ep] = {
            "path": path, "http_status": status, "reached_backend": bool(hits),
            "salt_sent": salt,
            "salt_received": hits[0].get("cache_salt") if hits else None,
            "salt_preserved": bool(hits) and hits[0].get("cache_salt") == salt,
        }
    print(json.dumps(out, indent=2))
    if a.out:
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            json.dump(out, f, indent=2)


if __name__ == "__main__":
    main()
