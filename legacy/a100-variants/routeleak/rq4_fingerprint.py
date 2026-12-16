"""RQ4 PoC: System-prompt fingerprinting via cache-aware routing.

Attack scenario: a shared LLM platform offers K applications, each with a
distinct system prompt (public, unsalted — cached for efficiency). Victim
uses one. Attacker probes with each candidate and uses TTFT to identify
which application the victim is using.

This demonstrates a residual leak from shared public prefixes: even if the
router were fixed to namespace private content by cache_salt, public system
prompts (shared across tenants for cache efficiency) still create identifiable
co-location and cache-hit patterns.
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
    ap.add_argument("--n-prompts", type=int, default=5,
                    help="Number of candidate system prompts (K)")
    ap.add_argument("--prompt-words", type=int, default=500,
                    help="Words per system prompt (~1500 tokens)")
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--out", default="results.jsonl")
    args = ap.parse_args()

    rng = random.Random(args.seed)
    replicas = [f"http://127.0.0.1:{30001 + i}" for i in range(args.n_replicas)]
    K = args.n_prompts

    candidates = [rand_doc(rng, args.prompt_words) for _ in range(K)]
    print(f"Generated {K} candidate system prompts "
          f"(~{args.prompt_words} words each)", flush=True)

    async with httpx.AsyncClient(timeout=120) as c:
        correct = 0
        rows = []

        for trial in range(args.trials):
            for u in replicas:
                (await c.post(f"{u}/flush_cache")).raise_for_status()

            victim_idx = rng.randint(0, K - 1)
            victim_prompt = candidates[victim_idx] + " " + rand_doc(rng, 20)
            await ttft(c, args.url, args.model, victim_prompt)

            probe_order = list(range(K))
            rng.shuffle(probe_order)

            probe_ttfts = {}
            probe_cached = {}
            for j in probe_order:
                probe_prompt = candidates[j] + " ProbeQuery:"
                t, cached_t = await ttft(c, args.url, args.model, probe_prompt)
                probe_ttfts[j] = t
                probe_cached[j] = cached_t

            guess = min(probe_ttfts, key=probe_ttfts.get)
            hit = guess == victim_idx
            if hit:
                correct += 1

            row = {
                "trial": trial,
                "victim_idx": victim_idx,
                "guess": guess,
                "correct": hit,
                "ttfts_ms": {str(j): round(1e3 * probe_ttfts[j], 1)
                             for j in range(K)},
                "cached": {str(j): probe_cached[j] for j in range(K)},
                "matching_ttft_ms": round(1e3 * probe_ttfts[victim_idx], 1),
                "min_nonmatching_ttft_ms": round(1e3 * min(
                    probe_ttfts[j] for j in range(K) if j != victim_idx), 1),
                "tag": args.tag,
                "seed": args.seed,
            }
            rows.append(row)

            if (trial + 1) % 10 == 0:
                print(json.dumps({
                    "trials": trial + 1,
                    "accuracy": round(correct / (trial + 1), 3),
                    "last_correct": hit,
                    "matching_ttft": row["matching_ttft_ms"],
                    "min_nonmatch_ttft": row["min_nonmatching_ttft_ms"],
                }), flush=True)

        accuracy = correct / args.trials
        matching = sorted(r["matching_ttft_ms"] for r in rows)
        nonmatching = sorted(r["min_nonmatching_ttft_ms"] for r in rows)
        summary = {
            "tag": args.tag, "seed": args.seed, "K": K,
            "trials": args.trials,
            "accuracy": round(accuracy, 3),
            "random_baseline": round(1.0 / K, 3),
            "median_matching_ttft_ms": round(matching[len(matching) // 2], 1),
            "median_nonmatching_ttft_ms": round(nonmatching[len(nonmatching) // 2], 1),
        }
        print(json.dumps(summary), flush=True)

        with open(args.out, "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
