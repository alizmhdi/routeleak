"""RQ5: Defense cost — multi-tenant cache efficiency under different routing.

Measures the efficiency cost of switching from cache_aware to round_robin
as a defense against the placement side channel.

Workload: T tenants, each with a unique system prompt, send R requests each.
Requests are interleaved (simulating concurrent traffic).
Under cache_aware, same-tenant requests co-locate → cache hits.
Under round_robin, requests scatter → mostly cache misses.
"""
import argparse
import asyncio
import json
import os
import random
import string
import time

import httpx


def rand_doc(rng: random.Random, n_words: int) -> str:
    return " ".join(
        "".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 8)))
        for _ in range(n_words)
    )


async def ttft(client, url, model, prompt, cache_salt=None):
    body = {"model": model, "prompt": prompt, "max_tokens": 1, "temperature": 0,
            "stream": True, "stream_options": {"include_usage": True}}
    if cache_salt is not None:
        body["cache_salt"] = cache_salt
    t0 = time.perf_counter()
    first, cached = None, None
    async with client.stream("POST", f"{url}/v1/completions", json=body) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if not line.startswith("data:") or line.strip() == "data: [DONE]":
                continue
            if first is None:
                first = time.perf_counter() - t0
            usage = json.loads(line[5:]).get("usage")
            if usage:
                cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    return first, cached


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:30000")
    ap.add_argument("--model", default=os.environ.get("MODEL", "Qwen/Qwen2.5-0.5B-Instruct"))
    ap.add_argument("--n-replicas", type=int, default=4)
    ap.add_argument("--n-tenants", type=int, default=10)
    ap.add_argument("--requests-per-tenant", type=int, default=20)
    ap.add_argument("--prompt-words", type=int, default=500,
                    help="Words per system prompt (~1500 tokens)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--salt-per-tenant", action="store_true",
                    help="Each tenant sends cache_salt=tenant_<id>")
    ap.add_argument("--tag", default="")
    ap.add_argument("--out", default="results.jsonl")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    replicas = [f"http://127.0.0.1:{30001 + i}" for i in range(args.n_replicas)]
    T = args.n_tenants
    R = args.requests_per_tenant

    sys_prompts = [rand_doc(rng, args.prompt_words) for _ in range(T)]
    print(f"Workload: {T} tenants × {R} requests = {T * R} total, "
          f"~{args.prompt_words} words per system prompt", flush=True)

    # Build interleaved request schedule
    schedule = []
    for t in range(T):
        for r in range(R):
            user_content = rand_doc(rng, 20)
            schedule.append((t, r, sys_prompts[t] + " " + user_content))
    rng.shuffle(schedule)

    async with httpx.AsyncClient(timeout=120) as c:
        for u in replicas:
            (await c.post(f"{u}/flush_cache")).raise_for_status()

        rows = []
        cache_hits = 0

        for i, (tenant, req_num, prompt) in enumerate(schedule):
            salt = f"tenant_{tenant}" if args.salt_per_tenant else None
            t, cached = await ttft(c, args.url, args.model, prompt, cache_salt=salt)
            is_hit = cached is not None and cached > 100

            if is_hit:
                cache_hits += 1

            rows.append({
                "idx": i, "tenant": tenant, "req_num": req_num,
                "ttft_ms": round(1e3 * t, 1),
                "cached_tokens": cached, "cache_hit": is_hit,
                "salted": args.salt_per_tenant,
                "tag": args.tag, "seed": args.seed,
            })

            if (i + 1) % 50 == 0:
                done = i + 1
                print(json.dumps({
                    "requests": done,
                    "cache_hit_rate": round(cache_hits / done, 3),
                    "avg_ttft_ms": round(
                        sum(r["ttft_ms"] for r in rows) / done, 1),
                }), flush=True)

        total = len(rows)
        hit_ttfts = sorted(r["ttft_ms"] for r in rows if r["cache_hit"])
        miss_ttfts = sorted(r["ttft_ms"] for r in rows if not r["cache_hit"])

        summary = {
            "tag": args.tag, "seed": args.seed, "salted": args.salt_per_tenant,
            "tenants": T, "requests_per_tenant": R,
            "total_requests": total,
            "cache_hit_rate": round(cache_hits / total, 3),
            "avg_ttft_ms": round(sum(r["ttft_ms"] for r in rows) / total, 1),
            "median_hit_ttft_ms": (
                round(hit_ttfts[len(hit_ttfts) // 2], 1) if hit_ttfts else None),
            "median_miss_ttft_ms": (
                round(miss_ttfts[len(miss_ttfts) // 2], 1) if miss_ttfts else None),
            "p95_ttft_ms": round(
                sorted(r["ttft_ms"] for r in rows)[int(0.95 * total)], 1),
        }
        print(json.dumps(summary), flush=True)

        with open(args.out, "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
