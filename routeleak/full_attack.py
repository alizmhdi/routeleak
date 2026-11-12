"""End-to-end black-box prefix-fingerprinting attack through a cache-aware router.

Threat model (closed-world, black-box): a victim tenant repeatedly uses ONE of K known
candidate prefixes (think: which application / system prompt). The attacker sees only
its own time-to-first-token (TTFT) through the same router -- no salt, no operator
access, no cross-tenant cache read -- and must identify which candidate the victim uses.

Mechanism: cache-aware routing co-locates the attacker's probe for candidate C onto the
replica that already has C cached (because the router routes C by prefix to the replica
the victim primed). That replica serves the attacker's probe from the prefix cache -> low
TTFT. Candidates the victim never used are cold (full prefill) -> high TTFT.
  guess = argmin_k TTFT(candidate_k)

Under round_robin the probe reaches the victim's replica only 1/N of the time, so the
signal is diluted to ~1/K accuracy. That contrast IS the amplification result, end to end.

No cache flush needed: every trial uses K FRESH random prefixes, so trials never pollute
each other. (Default regime = no cache_salt, the common real-world config.)
"""
import argparse
import asyncio
import json
import random
import statistics
import string
import time

import httpx


def rand_doc(rng, n):
    return " ".join("".join(rng.choices(string.ascii_lowercase, k=rng.randint(4, 9)))
                    for _ in range(n))


async def ttft(c, url, model, prefix, nonce, endpoint="completions"):
    if endpoint == "chat":
        path = "/v1/chat/completions"
        body = {"messages": [{"role": "system", "content": prefix},
                             {"role": "user", "content": nonce}]}
    else:
        path = "/v1/completions"
        body = {"prompt": f"{prefix} {nonce}"}
    body.update(model=model, max_tokens=1, temperature=0, stream=True)
    t0 = time.perf_counter()
    async with c.stream("POST", f"{url}{path}", json=body) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if line.startswith("data:") and "[DONE]" not in line:
                return time.perf_counter() - t0
    return None


async def run(url, model, endpoint, K, trials, words, gap, prime_reps, seed):
    rng = random.Random(seed)
    correct = 0
    ranks = []
    warm_ttfts, cold_ttfts = [], []
    async with httpx.AsyncClient(timeout=120) as c:
        # warm up CUDA graphs
        for _ in range(5):
            await ttft(c, url, model, rand_doc(rng, 40), "warm", endpoint)
        for t in range(trials):
            cands = [rand_doc(rng, words) for _ in range(K)]
            victim = rng.randrange(K)
            # victim primes its candidate on the cluster (router learns prefix->replica)
            for _ in range(prime_reps):
                await ttft(c, url, model, cands[victim], " Secret: " + rand_doc(rng, 4),
                           endpoint)
            await asyncio.sleep(gap)
            # attacker probes every candidate once, in random order, measures own TTFT
            order = list(range(K))
            rng.shuffle(order)
            times = [None] * K
            for k in order:
                times[k] = await ttft(c, url, model, cands[k], " Guess:", endpoint)
            guess = min(range(K), key=lambda k: times[k])
            if guess == victim:
                correct += 1
            # rank of victim's candidate among ascending TTFT (0 = fastest)
            ranks.append(sorted(range(K), key=lambda k: times[k]).index(victim))
            warm_ttfts.append(times[victim])
            cold_ttfts.extend(times[k] for k in range(K) if k != victim)
    med = lambda xs: round(1e3 * statistics.median([x for x in xs if x is not None]), 1)
    return {
        "top1_accuracy": round(correct / trials, 3),
        "chance": round(1 / K, 3),
        "mean_rank_of_victim": round(statistics.mean(ranks), 2),
        "victim_warm_med_ms": med(warm_ttfts),
        "other_cold_med_ms": med(cold_ttfts),
        "trials": trials, "K": K,
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", required=True)
    ap.add_argument("--model", default="qwen")
    ap.add_argument("--endpoint", default="completions", choices=["completions", "chat"])
    ap.add_argument("--candidates", type=int, default=10)
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--words", type=int, default=800)
    ap.add_argument("--gap", type=float, default=0.2)
    ap.add_argument("--prime-reps", type=int, default=1)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="")
    a = ap.parse_args()
    res = await run(a.url, a.model, a.endpoint, a.candidates, a.trials, a.words,
                    a.gap, a.prime_reps, a.seed)
    res["tag"] = a.tag
    print(json.dumps(res))


if __name__ == "__main__":
    asyncio.run(main())
