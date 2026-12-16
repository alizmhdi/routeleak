"""RQ2 PoC: does engine-level cache_salt isolation compose with cache-aware routing?

Hypothesis: the router's history-based index ignores cache_salt, so it still
co-locates requests with matching prefix text even when the engine isolates
caches by tenant salt.

Each trial (positive only, since we're measuring co-location):
  1. Flush all replica caches.
  2. Victim sends prefix P with cache_salt="tenant_victim" through the router.
  3. Attacker sends prefix P with cache_salt="tenant_attacker" through the router.
  4. Operator probes each replica directly to find:
     - Which replica holds the victim's cache entry (probe with victim's salt).
     - Which replica holds the attacker's cache entry (probe with attacker's salt).
  5. Record whether they landed on the SAME replica (co-location).

Also runs negative trials (different prefix) for TTFT AUC comparison.

Conditions tested by the orchestrator script:
  A. cache_aware + no salt  → RQ1 baseline (timing leak, AUC ≈ 1.0)
  B. cache_aware + salt     → timing signal gone, but co-location persists
  C. round_robin + salt     → no co-location, no timing signal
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


async def ttft(client: httpx.AsyncClient, url: str, model: str, prefix: str,
               suffix: str, cache_salt: str | None = None,
               endpoint: str = "completions"):
    """Returns (ttft_seconds, cached_tokens). On chat, prefix is the system
    message and suffix the user message."""
    if endpoint == "chat":
        path = "/v1/chat/completions"
        body = {"messages": [{"role": "system", "content": prefix},
                             {"role": "user", "content": suffix.strip()}]}
    else:
        path = "/v1/completions"
        body = {"prompt": prefix + suffix}
    body.update(model=model, max_tokens=1, temperature=0, stream=True,
                stream_options={"include_usage": True})
    if cache_salt is not None:
        body["cache_salt"] = cache_salt
    t0 = time.perf_counter()
    first, cached = None, None
    async with client.stream("POST", f"{url}{path}", json=body) as r:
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


async def flush(client: httpx.AsyncClient, url: str, tries: int = 50):
    """POST /flush_cache, retrying while the replica refuses (400). SGLang
    refuses while a request is still running, and a request sent straight to a
    replica can outlive the client's stream by a few milliseconds."""
    for _ in range(tries):
        r = await client.post(f"{url}/flush_cache")
        if r.status_code != 400:
            break
        await asyncio.sleep(0.02)
    r.raise_for_status()


def find_replica(cached_list: list[int | None]) -> int | None:
    """Return index of the replica that has a cache hit (>100 tokens), or None."""
    for i, c in enumerate(cached_list):
        if c is not None and c > 100:
            return i
    return None


def auc(pos, neg):
    if not pos or not neg:
        return float("nan")
    wins = sum((n > p) + 0.5 * (n == p) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:30000")
    ap.add_argument("--victim-url", default=None,
                    help="Send the victim's request here instead of --url "
                         "(e.g. straight to a replica, bypassing the router)")
    ap.add_argument("--model", default=os.environ.get("MODEL", "Qwen/Qwen2.5-0.5B-Instruct"))
    ap.add_argument("--n-replicas", type=int, default=4)
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--doc-words", type=int, default=1500)
    ap.add_argument("--gap", type=float, default=0.2)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--use-salt", action="store_true",
                    help="Pass cache_salt per tenant (victim vs attacker)")
    ap.add_argument("--endpoint", choices=["completions", "chat"],
                    default="completions")
    ap.add_argument("--out", default="results.jsonl")
    args = ap.parse_args()
    ep = args.endpoint

    rng = random.Random(args.seed)
    replicas = [f"http://127.0.0.1:{30001 + i}" for i in range(args.n_replicas)]
    victim_salt = "tenant_victim" if args.use_salt else None
    attacker_salt = "tenant_attacker" if args.use_salt else None
    victim_url = args.victim_url or args.url
    rows = []

    async with httpx.AsyncClient(timeout=120) as c:
        # warm up
        for u in dict.fromkeys([args.url, victim_url]):
            for _ in range(8):
                await ttft(c, u, args.model, rand_doc(rng, 50), " warmup",
                           endpoint=ep)

        for i in range(args.trials):
            # flush all caches so trials are independent
            for u in replicas:
                await flush(c, u)

            prefix = rand_doc(rng, args.doc_words)
            positive = rng.random() < 0.5
            # Drawn every trial, before the victim's request, so the client
            # does the same work before a positive and a negative probe.
            # (Generating it only on negatives, right before the timed probe,
            # made negatives ~0.4 ms faster.)
            decoy = rand_doc(rng, args.doc_words)

            # 1. Victim sends the prefix (through the router unless --victim-url)
            v_t, v_cached = await ttft(
                c, victim_url, args.model,
                prefix, " Secret: " + rand_doc(rng, 5),
                cache_salt=victim_salt, endpoint=ep)
            await asyncio.sleep(args.gap)

            # 2. Attacker probes: same prefix (positive) or fresh one (negative)
            probe_prefix = prefix if positive else decoy
            a_t, a_cached = await ttft(
                c, args.url, args.model,
                probe_prefix, " Guess:",
                cache_salt=attacker_salt, endpoint=ep)

            # 3. Operator-side: find which replica holds each tenant's cache
            victim_replica = None
            attacker_replica = None
            if positive:
                v_per_rep = []
                a_per_rep = []
                for u in replicas:
                    _, vc = await ttft(c, u, args.model,
                                      prefix, " VictimProbe:",
                                      cache_salt=victim_salt, endpoint=ep)
                    _, ac = await ttft(c, u, args.model,
                                      prefix, " AttackerProbe:",
                                      cache_salt=attacker_salt, endpoint=ep)
                    v_per_rep.append(vc)
                    a_per_rep.append(ac)
                victim_replica = find_replica(v_per_rep)
                attacker_replica = find_replica(a_per_rep)

            row = {
                "trial": i,
                "positive": positive,
                "ttft": a_t,
                "cached_tokens": a_cached,
                "use_salt": args.use_salt,
                "endpoint": ep,
                "url": args.url,
                "victim_url": victim_url,
                "victim_replica": victim_replica,
                "attacker_replica": attacker_replica,
                "colocated": (victim_replica is not None
                              and victim_replica == attacker_replica)
                             if positive else None,
                "tag": args.tag,
                "seed": args.seed,
            }
            rows.append(row)

    # Summary
    pos = [r["ttft"] for r in rows if r["positive"]]
    neg = [r["ttft"] for r in rows if not r["positive"]]
    med = lambda xs: sorted(xs)[len(xs) // 2] if xs else 0

    pos_rows = [r for r in rows if r["positive"]]
    n_colocated = sum(1 for r in pos_rows if r["colocated"])
    n_pos_with_data = sum(1 for r in pos_rows
                          if r["victim_replica"] is not None)

    hits = [r for r in pos_rows if (r["cached_tokens"] or 0) > 100]

    summary = {
        "tag": args.tag, "seed": args.seed, "use_salt": args.use_salt,
        "endpoint": ep,
        "auc": round(auc(pos, neg), 3),
        "pos_hit_rate": round(len(hits) / max(1, len(pos)), 3),
        "colocation_rate": round(n_colocated / max(1, n_pos_with_data), 3),
        "pos_med_ms": round(1e3 * med(pos), 2),
        "neg_med_ms": round(1e3 * med(neg), 2),
        "n_pos": len(pos), "n_neg": len(neg),
    }
    print(json.dumps(summary))

    with open(args.out, "a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
