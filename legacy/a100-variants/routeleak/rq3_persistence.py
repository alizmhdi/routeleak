"""RQ3 PoC: does the router's placement memory outlive the GPU cache?

Hypothesis: the router's prefix index persists indefinitely while GPU cache
entries are evicted under memory pressure. So the placement leak (co-location)
outlives the timing leak (TTFT speedup).

Experiment:
  1. Victim sends prefix P through the router → lands on replica R, cached.
  2. Send batches of filler requests (unique prefixes) through the router.
     Normal multi-tenant traffic gradually fills GPU caches.
  3. After each batch, measure:
     a. GPU cache: does the victim's entry still produce a cache hit on R?
     b. Router placement: does a matching-prefix request still route to R?
  4. Continue until the victim's GPU cache entry is evicted.
  5. Keep measuring co-location after eviction to confirm the router remembers.

Expected: GPU cache hit drops to 0 after enough filler traffic, but the router
keeps routing matching-prefix requests to R (co-location = 1).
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


async def ttft(client: httpx.AsyncClient, url: str, model: str, prompt: str,
               cache_salt: str | None = None):
    """Returns (ttft_seconds, cached_tokens)."""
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


def find_replica(cached_list: list[int | None]) -> int | None:
    """Return index of the replica with a cache hit (>100 tokens), or None."""
    for i, c in enumerate(cached_list):
        if c is not None and c > 100:
            return i
    return None


async def send_filler_batch(client, router_url, model, rng, batch_size, doc_words):
    """Send a batch of unique filler requests through the router."""
    for _ in range(batch_size):
        prompt = rand_doc(rng, doc_words) + " Filler:"
        await ttft(client, router_url, model, prompt)


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:30000")
    ap.add_argument("--model", default=os.environ.get("MODEL", "Qwen/Qwen2.5-0.5B-Instruct"))
    ap.add_argument("--n-replicas", type=int, default=4)
    ap.add_argument("--doc-words", type=int, default=1500,
                    help="Words per prefix (~4700 tokens)")
    ap.add_argument("--filler-batch", type=int, default=50,
                    help="Filler requests per measurement round")
    ap.add_argument("--max-rounds", type=int, default=40,
                    help="Max rounds of filler before stopping")
    ap.add_argument("--extra-rounds", type=int, default=5,
                    help="Extra rounds after GPU cache eviction")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--out", default="results.jsonl")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    replicas = [f"http://127.0.0.1:{30001 + i}" for i in range(args.n_replicas)]
    victim_salt = "tenant_victim"

    async with httpx.AsyncClient(timeout=120) as c:
        # Flush all caches
        for u in replicas:
            (await c.post(f"{u}/flush_cache")).raise_for_status()

        # Warm up
        for _ in range(8):
            await ttft(c, args.url, args.model, rand_doc(rng, 50))

        # Step 1: Victim sends prefix through the router
        victim_prefix = rand_doc(rng, args.doc_words)
        victim_prompt = victim_prefix + " Secret: " + rand_doc(rng, 5)
        await ttft(c, args.url, args.model, victim_prompt, cache_salt=victim_salt)

        # Find which replica holds the victim's cache (operator-side)
        v_per_rep = []
        for u in replicas:
            _, vc = await ttft(c, u, args.model,
                               victim_prefix + " OperatorProbe:",
                               cache_salt=victim_salt)
            v_per_rep.append(vc)
        victim_replica = find_replica(v_per_rep)
        print(f"victim landed on replica {victim_replica} "
              f"(cached per replica: {v_per_rep})", flush=True)

        if victim_replica is None:
            print("ERROR: could not find victim's replica", flush=True)
            return

        # Step 2-4: Send filler batches and measure after each
        rows = []
        eviction_round = None
        total_fillers = 0

        for rnd in range(args.max_rounds):
            # Send filler batch through the router
            await send_filler_batch(c, args.url, args.model, rng,
                                    args.filler_batch, args.doc_words)
            total_fillers += args.filler_batch

            # Measure GPU cache: probe victim's replica directly
            _, gpu_cached = await ttft(
                c, replicas[victim_replica], args.model,
                victim_prefix + " GPUProbe:",
                cache_salt=victim_salt)
            gpu_hit = gpu_cached is not None and gpu_cached > 100

            # Measure router placement: send through router with a unique
            # salt per round (so probes don't accumulate across rounds and
            # we don't re-populate the victim's cache entry)
            round_salt = f"probe_round_{rnd}"
            router_t, router_cached = await ttft(
                c, args.url, args.model,
                victim_prefix + " RouterProbe:",
                cache_salt=round_salt)

            # Check which replica the router sent this probe to
            p_per_rep = []
            for u in replicas:
                _, pc = await ttft(c, u, args.model,
                                   victim_prefix + " WhichReplica:",
                                   cache_salt=round_salt)
                p_per_rep.append(pc)
            probe_replica = find_replica(p_per_rep)
            colocated = probe_replica == victim_replica

            row = {
                "round": rnd,
                "total_fillers": total_fillers,
                "gpu_cached": gpu_cached,
                "gpu_hit": gpu_hit,
                "router_ttft": router_t,
                "probe_replica": probe_replica,
                "victim_replica": victim_replica,
                "colocated": colocated,
                "tag": args.tag,
                "seed": args.seed,
            }
            rows.append(row)
            print(json.dumps({
                "round": rnd, "fillers": total_fillers,
                "gpu_hit": gpu_hit, "gpu_cached": gpu_cached,
                "colocated": colocated, "router_ttft_ms": round(1e3 * router_t, 1),
            }), flush=True)

            # Track when GPU cache is first evicted
            if not gpu_hit and eviction_round is None:
                eviction_round = rnd
                print(f">> GPU cache evicted at round {rnd} "
                      f"({total_fillers} fillers)", flush=True)

            # After eviction, run extra rounds then stop
            if eviction_round is not None and rnd >= eviction_round + args.extra_rounds:
                break

        # Summary
        post_eviction = [r for r in rows if not r["gpu_hit"]]
        pre_eviction = [r for r in rows if r["gpu_hit"]]
        summary = {
            "tag": args.tag, "seed": args.seed,
            "eviction_round": eviction_round,
            "eviction_fillers": rows[eviction_round]["total_fillers"] if eviction_round is not None else None,
            "pre_eviction_colocation": (sum(1 for r in pre_eviction if r["colocated"]) /
                                        max(1, len(pre_eviction))),
            "post_eviction_colocation": (sum(1 for r in post_eviction if r["colocated"]) /
                                          max(1, len(post_eviction))),
            "post_eviction_rounds": len(post_eviction),
        }
        print(json.dumps(summary), flush=True)

        with open(args.out, "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
