"""Background multi-tenant load for the placement-oracle load sweep (gate 3).

Keeps ``--per-replica`` completion requests in flight on *each* SGLang replica
(sent directly, bypassing the router, so every engine carries the same load),
each with a fresh random prefix and a unique salt, so every engine is
continuously decoding unrelated tenants' traffic while the attack runs. This is
the noise the anchor-interference read has to survive: the idle-system result
only matters if the signal holds up when the engines are busy.

Runs until SIGTERM/SIGINT, printing a heartbeat with completed-request counts so
the sweep driver can confirm the load actually ramped.
"""
import argparse
import asyncio
import os
import random
import signal
import string
import time

import httpx


def rand_doc(rng: random.Random, n_words: int) -> str:
    return " ".join(
        "".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 8)))
        for _ in range(n_words)
    )


async def slot(client, url, model, doc_words, max_tokens, seed, counter, errors):
    """One in-flight request at a time against `url`; refire on completion."""
    rng = random.Random(seed)
    k = 0
    while True:
        k += 1
        prompt = rand_doc(rng, doc_words) + " bg:"
        try:
            r = await client.post(
                f"{url}/v1/completions",
                json={"model": model, "prompt": prompt, "max_tokens": max_tokens,
                      "temperature": 0, "cache_salt": f"bg_{seed}_{k}"})
            if r.status_code == 200:
                counter[0] += 1
            else:
                errors[0] += 1
                await asyncio.sleep(0.2)
        except Exception:
            errors[0] += 1
            await asyncio.sleep(0.2)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--base-port", type=int, default=30001)
    ap.add_argument("--n-replicas", type=int, default=3)
    ap.add_argument("--per-replica", type=int, default=2,
                    help="concurrent in-flight requests held on each engine")
    ap.add_argument("--model", default=os.environ.get("MODEL", "Qwen/Qwen2.5-1.5B-Instruct"))
    ap.add_argument("--doc-words", type=int, default=200)
    ap.add_argument("--max-tokens", type=int, default=64)
    a = ap.parse_args()

    urls = [f"http://127.0.0.1:{a.base_port + i}" for i in range(a.n_replicas)]
    counter, errors = [0], [0]
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for s in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(s, stop.set)

    async with httpx.AsyncClient(timeout=120) as client:
        tasks, sd = [], 0
        for u in urls:
            for _ in range(a.per_replica):
                sd += 1
                tasks.append(asyncio.create_task(
                    slot(client, u, a.model, a.doc_words, a.max_tokens,
                         1000 + sd, counter, errors)))
        print(f"bg_load: {a.per_replica}/replica x {a.n_replicas} = {len(tasks)} in-flight",
              flush=True)
        t0, last = time.time(), 0
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=5)
            except asyncio.TimeoutError:
                pass
            now = counter[0]
            print(f"bg_load: t={int(time.time()-t0)}s done={now} (+{now-last}/5s) err={errors[0]}",
                  flush=True)
            last = now
        for t in tasks:
            t.cancel()
    print("bg_load: stopped", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
