"""Does closing a stream at its first event cancel the request on the engine?

Opens N streamed /v1/completions requests (max_tokens large) through URL, closes each
right after its first `data:` event (as the activity harness's victims do), waits, and
reads vllm:num_requests_running from the engines' /metrics. If cancellation propagates
through every hop, the engines return to ~0 running requests; if not, the abandoned
generations keep running. Usage:
  cancel_check.py --url http://127.0.0.1:8888 --metrics http://127.0.0.1:8001/metrics,... \
      [--header 'routing-strategy: random']
"""
import argparse
import asyncio
import json
import re
import time

import httpx


async def probe(c, url, model):
    """1-token streamed probe with a fresh prefix and salt; seconds to first event."""
    body = {"model": model, "prompt": f"probe {time.time_ns()} " + "token " * 40, "max_tokens": 1,
            "stream": True, "cache_salt": f"pr-{time.time_ns()}"}
    t0 = time.perf_counter()
    async with c.stream("POST", url + "/v1/completions", json=body) as r:
        async for line in r.aiter_lines():
            if line.startswith("data:"):
                return round(1e3 * (time.perf_counter() - t0), 1)


METRIC = "vllm:num_requests_running"


async def running(c, murls):
    out = []
    for u in murls:
        if not u:
            continue
        t = (await c.get(u)).text
        m = re.findall(r'^' + re.escape(METRIC) + r'\{[^}]*\} ([0-9.e+]+)$', t, re.M)
        out.append(sum(float(x) for x in m))
    return out


async def one(c, url, model, i, max_tokens, hold=False):
    body = {"model": model, "prompt": f"cancel check {i} " + "word " * 50, "max_tokens": max_tokens,
            "stream": True, "ignore_eos": True, "cache_salt": f"cc-{i}-{time.time_ns()}"}
    async with c.stream("POST", url + "/v1/completions", json=body) as r:
        async for line in r.aiter_lines():
            if line.startswith("data:") and not hold:
                return  # close at first event (hold: positive control, read to the end)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--metrics", default="", help="engine /metrics URLs (comma-separated); optional")
    ap.add_argument("--model", default="qwen")
    ap.add_argument("--n", type=int, default=16)
    ap.add_argument("--max-tokens", type=int, default=1024)
    ap.add_argument("--header", action="append", default=[])
    ap.add_argument("--metric", default="vllm:num_requests_running",
                    help="gauge summed over label sets, e.g. Ray's exported name")
    ap.add_argument("--at", default="0.2,1,3", help="sample times (s) after closing the streams")
    ap.add_argument("--hold", action="store_true", help="positive control: keep the streams open")
    a = ap.parse_args()
    a.at = [float(x) for x in a.at.split(",")]
    global METRIC
    METRIC = a.metric
    hdr = {k.strip(): v.strip() for k, v in (h.split(":", 1) for h in a.header)}
    murls = a.metrics.split(",")
    async with httpx.AsyncClient(timeout=60, headers=hdr) as c, httpx.AsyncClient(timeout=10) as m:
        base = [await probe(c, a.url, a.model) for _ in range(4)]
        before = await running(m, murls)
        if a.hold:  # positive control: keep the streams open while sampling
            held = [asyncio.create_task(one(c, a.url, a.model, i, a.max_tokens, True)) for i in range(a.n)]
            await asyncio.sleep(1.0)
        else:
            await asyncio.gather(*(one(c, a.url, a.model, i, a.max_tokens) for i in range(a.n)))
        samples = []
        for dt in a.at:
            await asyncio.sleep(dt - (samples[-1][0] if samples else 0))
            samples.append((dt, await running(m, murls), [await probe(c, a.url, a.model) for _ in range(2)]))
        if a.hold:
            for t in held:
                t.cancel()
    print(json.dumps({"url": a.url, "n": a.n, "hold": a.hold, "metric": a.metric, "headers": hdr, "before": before, "probe_ms_before": base,
                      "after": {f"{dt}s": {"running": r, "probe_ms": pr} for dt, r, pr in samples}}))


if __name__ == "__main__":
    asyncio.run(main())
