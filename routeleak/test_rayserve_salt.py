"""Does Ray Serve LLM (PrefixCacheAffinityRouter + vLLM) honor `cache_salt` for
cross-tenant prefix-cache isolation?

Ray's ingress does not populate usage.prompt_tokens_details.cached_tokens, so this
port uses the black-box TTFT signal (which is the attacker's signal anyway): a
prefix-cache hit is ~4x faster than a cold prefill on this model.

Per trial (fresh random prefix each time):
  A_first      salt=tenant_A  -> COLD  (first time this prefix is seen)
  A_again      salt=tenant_A  -> WARM  (cache hit; proves caching works under salt A)
  B_other_salt salt=tenant_B  -> WARM  == SALT DROPPED (B reuses A's cache)
                                 COLD  == salt honored  (different namespace)
  no_salt      salt=None      -> reference

Verdict per endpoint uses the gap between the A_first (cold) and A_again (warm)
medians: B_other_salt is classified WARM if it sits within the lower (warm) half.
Run against a 1-replica app (pure engine behavior) and an N-replica prefix-router
app (router co-locates same-prefix requests, so a shared hit is the router's doing).
"""
import argparse
import asyncio
import random
import statistics
import string
import time

import httpx

PATHS = {"completions": "/v1/completions", "chat": "/v1/chat/completions"}


def rand_doc(rng, n):
    return " ".join("".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 8)))
                    for _ in range(n))


def body_for(endpoint, model, prefix, nonce, salt):
    if endpoint == "chat":
        body = {"messages": [{"role": "system", "content": prefix},
                             {"role": "user", "content": nonce}]}
    else:
        body = {"prompt": f"{prefix} {nonce}"}
    body.update(model=model, max_tokens=1, temperature=0, stream=True)
    if salt is not None:
        body["cache_salt"] = salt
    return body


async def ttft(c, url, endpoint, model, prefix, nonce, salt):
    t0 = time.perf_counter()
    async with c.stream("POST", f"{url}{PATHS[endpoint]}",
                        json=body_for(endpoint, model, prefix, nonce, salt)) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if line.startswith("data:") and "[DONE]" not in line:
                return time.perf_counter() - t0
    return None


async def run_endpoint(c, url, model, endpoint, rng, trials, prefix_words, gap):
    labels = [("A_first", "tenant_A"), ("A_again", "tenant_A"),
              ("B_other_salt", "tenant_B"), ("no_salt", None)]
    samples = {k: [] for k, _ in labels}
    for _ in range(trials):
        prefix = "tenant-isolation check. " + rand_doc(rng, prefix_words)
        for label, salt in labels:
            t = await ttft(c, url, endpoint, model, prefix, f"probe {label}", salt)
            samples[label].append(1e3 * t)
            await asyncio.sleep(gap)
    med = {k: round(statistics.median(v), 1) for k, v in samples.items()}
    cold, warm = med["A_first"], med["A_again"]
    midpoint = (cold + warm) / 2
    # B is "warm" (salt dropped) if it is faster than the cold/warm midpoint.
    if warm >= cold - 5:
        verdict = "INCONCLUSIVE (no warm speedup on A_again; caching not observed)"
    elif med["B_other_salt"] < midpoint:
        verdict = "SALT DROPPED (B reused A's cache)"
    else:
        verdict = "salt honored (B stayed cold)"
    return med, midpoint, verdict


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--model", default="qwen")
    ap.add_argument("--trials", type=int, default=5)
    ap.add_argument("--prefix-words", type=int, default=1000)
    ap.add_argument("--gap", type=float, default=0.15)
    ap.add_argument("--seed", type=int, default=0)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    async with httpx.AsyncClient(timeout=120) as c:
        # warm up CUDA graphs so the first real trial isn't an outlier
        for _ in range(4):
            await ttft(c, args.url, "completions", args.model,
                       rand_doc(rng, 40), "warmup", None)
        for endpoint in PATHS:
            med, mid, verdict = await run_endpoint(
                c, args.url, args.model, endpoint, rng,
                args.trials, args.prefix_words, args.gap)
            print(f"{endpoint:11s} median_ms={med}  (warm/cold midpoint={mid:.0f})  "
                  f"-> {verdict}")


if __name__ == "__main__":
    asyncio.run(main())
