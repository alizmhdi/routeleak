**Where:** public GitHub issue at https://github.com/sgl-project/sglang/issues/new (bug report template; SGLang has no `SECURITY.md`). Optional: the new `sgl-router` already fixes this, so the request is about the old `sglang-router` package.
**Title:** [Bug] sglang-router 0.3.2: `cache_aware` prefix tree ignores `cache_salt`, co-locating differently salted tenants

---

### Describe the bug

In `sglang-router` 0.3.2 (`sgl-model-gateway` at tag `v0.5.19`), the `cache_aware`
policy matches and inserts the raw request text in a prefix tree per (pool, model):
`sgl-model-gateway/src/policies/cache_aware.rs:170` and `:387-436`. `cache_salt` is
not part of the key.

On `/v1/completions`, the router forwards the salt, so the engine correctly refuses
KV reuse across salts. The router, however, still sends a salt-B request to the
worker that holds the same text under salt A. On chat completions the salt is dropped
entirely; that is #48793, with a fix in #48845.

**Why it matters.** Tenants that are isolated by `cache_salt` are steered onto the
same worker whenever their prompts share a prefix. We ran two vLLM 0.11.0 engines
behind `sglang-router` 0.3.2 (`cache_aware`) with a distinct salt per tenant. An
attacker that sends prefixes it knows or guesses could, from its own latency:

- tell when another tenant was active with a given prefix: active-vs-idle AUC 1.00,
  against 0.70-0.86 for a fresh-prefix probe;
- pick which of 10 candidate prefixes that tenant was using, in 100% of 120 trials
  (chance 10%).

This works through contention on the shared worker, not through cache hits; with
distinct salts, the cache-hit signal was at chance (9% vs 8%). Rebuilding 0.3.2 with
only a salt-first routing key cut identification to 12%, while identical requests
still stayed together.

**Current state and request.** The new `sgl-router` (0.1.0 on PyPI) already scopes
prefix lookups by a `CacheNamespace` that includes `cache_salt` and the LoRA name,
so new deployments are not affected. However, `sglang-router` 0.3.2 is still the
latest release of that package. Would you consider either of these?

- a patch release that keys the `cache_aware` tree by a salt digest placed before
  the text;
- a deprecation notice pointing users who rely on `cache_salt` to `sgl-router`.

### Reproduction

The script below needs no GPU and no SGLang engine: only `pip install
sglang-router==0.3.2` and the Python standard library.

It starts two mock OpenAI-compatible workers that record which worker received each
request, then launches the router in front of them, first with `cache_aware` and
then with `random` as the control.

1. Tenant A sends 50 fresh prompts concurrently, with `cache_salt: "tenant-a"`. Each
   mock worker takes 150 ms per request, so load balancing spreads them across both
   workers.
2. Tenant B then resends each prompt one at a time, in shuffled order, with
   `cache_salt: "tenant-b"`.
3. The script reports how often tenant B's request lands on the worker that served
   tenant A's identical text.

Tenant A's requests are sent concurrently on purpose. When requests arrive one at a
time on an idle router, `cache_aware` keeps sending them to one worker, which would
make co-location trivially 1.00.

```bash
pip install sglang-router==0.3.2
python sglang_router_salt_repro.py
```

<details>
<summary><code>sglang_router_salt_repro.py</code></summary>

```python
"""sglang-router 0.3.2: cache_aware routes by prompt text only and ignores cache_salt.

Needs no GPU and nothing beyond `pip install sglang-router==0.3.2`; everything
else is the Python standard library. The script starts two mock OpenAI-compatible
workers that record which worker received each request, then launches the router
in front of them. Tenant A first sends 50 fresh prompts concurrently with
cache_salt "tenant-a"; each worker takes 150 ms per request, so load balancing
spreads them across both workers. Tenant B then sends each prompt again, one at a
time and in shuffled order, with cache_salt "tenant-b". The script reports how often
tenant B's request reaches the worker that served tenant A's identical text.

The engine never reuses KV across salts, so a salt-aware router has no reason to
co-locate the pair; the expected rate is about 0.5, which the `random` policy shows.
"""
import json
import random
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
from concurrent.futures import ThreadPoolExecutor
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

PAIRS = 50
SERVICE_TIME = 0.15  # seconds per request on each mock worker
WORDS = ("alpha beta gamma delta kernel cache route token tenant shard queue "
         "prefix block vector model batch replica latency salt worker").split()


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def start_worker(name, log):
    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _json(self, obj):
            data = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

        def do_GET(self):  # health and worker-info probes made by the router
            if self.path.startswith("/v1/models"):
                self._json({"object": "list", "data": [{"id": "mock", "object": "model"}]})
            elif self.path.startswith("/get_model_info"):
                self._json({"model_path": "mock", "tokenizer_path": "mock",
                            "is_generation": True})
            elif self.path.startswith("/get_server_info"):
                self._json({"version": "mock", "model_path": "mock"})
            else:
                self._json({"status": "ok"})

        def do_POST(self):
            body = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            log.append((name, body.get("cache_salt"), body.get("prompt")))
            time.sleep(SERVICE_TIME)
            self._json({"id": "x", "object": "text_completion", "model": "mock",
                        "choices": [{"index": 0, "text": "ok", "finish_reason": "stop"}]})

    port = free_port()
    server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    return f"http://127.0.0.1:{port}"


def post(url, body):
    req = urllib.request.Request(url, json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    urllib.request.urlopen(req, timeout=30).read()


def run(policy, workers, log):
    port = free_port()
    out = tempfile.NamedTemporaryFile("w+", suffix=".log", delete=False)
    router = subprocess.Popen(
        [sys.executable, "-m", "sglang_router.launch_router", "--worker-urls", *workers,
         "--policy", policy, "--host", "127.0.0.1", "--port", str(port),
         "--prometheus-port", str(free_port())], stdout=out, stderr=subprocess.STDOUT)
    base = f"http://127.0.0.1:{port}"
    try:
        for _ in range(60):
            try:
                urllib.request.urlopen(base + "/health", timeout=2)
                break
            except OSError:
                time.sleep(1)
        else:
            sys.exit(f"router did not start; see {out.name}")
        rng = random.Random(0)
        prompts = [f"{policy} {i} " + " ".join(rng.choice(WORDS) for _ in range(300))
                   for i in range(PAIRS)]

        def send(prompt, salt):
            post(base + "/v1/completions", {"model": "mock", "prompt": prompt,
                                            "max_tokens": 1, "cache_salt": salt})

        with ThreadPoolExecutor(16) as pool:  # tenant A, concurrently
            list(pool.map(lambda p: send(p, "tenant-a"), prompts))
        for p in rng.sample(prompts, len(prompts)):  # tenant B, one at a time
            send(p, "tenant-b")
        served = {(salt, p): w for w, salt, p in log}
        same = sum(served["tenant-a", p] == served["tenant-b", p] for p in prompts)
        on_first = sum(served["tenant-a", p] == "worker-1" for p in prompts)
        print(f"{policy:12s} tenant-b on tenant-a's worker: {same}/{PAIRS} = {same / PAIRS:.2f}"
              f"   (tenant-a split: {on_first} on worker-1, {PAIRS - on_first} on worker-2)")
    finally:
        router.terminate()
        router.wait(timeout=30)


if __name__ == "__main__":
    log = []
    workers = [start_worker("worker-1", log), start_worker("worker-2", log)]
    for policy in ("cache_aware", "random"):
        run(policy, workers, log)
    salts = sorted({str(s) for _, s, _ in log})
    print(f"cache_salt values received by the workers: {salts}")
```

</details>

**Output** (the same in three runs; `random` gave 0.42, 0.50 and 0.46):

```
cache_aware  tenant-b on tenant-a's worker: 50/50 = 1.00   (tenant-a split: 25 on worker-1, 25 on worker-2)
random       tenant-b on tenant-a's worker: 25/50 = 0.50   (tenant-a split: 30 on worker-1, 20 on worker-2)
cache_salt values received by the workers: ['tenant-a', 'tenant-b']
```

**What this shows.** Tenant A's requests are spread evenly across the two workers,
and both salts reach the workers intact. Even so, under `cache_aware` every
tenant-B request follows tenant A's identical text to the same worker (1.00).

**Expected.** Because the engine will not reuse KV across salts, tenant B's
placement should not depend on where tenant A's text went, giving about 0.5 as
under `random`. This is the behaviour of the namespace-scoped lookup in the new
`sgl-router`.

**Timing impact on real engines.** We ran the same configuration in front of two
vLLM engines and measured the numbers given under "Why it matters" above. We can
share that harness on request.

### Environment

- **GPU-free reproduction above:**
  - `sglang-router` 0.3.2 (PyPI wheel), Python 3.15.2, macOS 27.2.1 (arm64).
  - No SGLang engine is involved; the workers are the mock servers in the script.
- **Timing measurements on real engines:**
  - Linux with 2× NVIDIA L40S (46 GB), driver 570, CUDA 12.8.
  - Two vLLM 0.11.0 engines (torch 2.8.0+cu128), one per GPU, serving
    Qwen2.5-1.5B-Instruct with prefix caching enabled.
  - `sglang-router` 0.3.2, `--policy cache_aware`, with `round_robin` as the
    control.
  - All requests went to `/v1/completions` with a per-tenant `cache_salt`.
- **About `sglang.check_env`:** its output is not included. The router was
  installed on its own, and the engines were vLLM. The behaviour is in the router's
  placement logic and does not depend on the engine, as the mock-worker
  reproduction shows.
