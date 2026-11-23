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
