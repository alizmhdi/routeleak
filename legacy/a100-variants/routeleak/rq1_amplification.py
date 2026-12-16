"""RQ1 PoC: does cache-aware routing restore the prefix-cache timing signal
that round-robin dilutes across replicas?

Each trial:
  1. victim sends  P_i = <fresh random document of ~L tokens> + <secret suffix>
  2. attacker sends either the same prefix (positive) or a fresh random prefix of
     equal length (negative), and records time-to-first-token.
Every trial uses fresh random text, so trials never share cache entries.
The attacker only sees its own latency. AUC(TTFT_neg > TTFT_pos) is the leakage.
All prompts are synthetic.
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


async def ttft(client: httpx.AsyncClient, url: str, model: str, prompt: str, tenant: str):
    """Returns (ttft_seconds, cached_tokens). cached_tokens is ground truth for
    analysis only (needs --enable-cache-report); the attacker model uses ttft."""
    body = {"model": model, "prompt": prompt, "max_tokens": 1, "temperature": 0,
            "stream": True, "stream_options": {"include_usage": True}}
    t0 = time.perf_counter()
    first, cached = None, None
    async with client.stream("POST", f"{url}/v1/completions", json=body,
                             headers={"X-Tenant": tenant}) as r:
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


def auc(pos, neg):
    # P(neg latency > pos latency); 0.5 = no signal, 1.0 = perfect
    wins = sum((n > p) + 0.5 * (n == p) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:30000")
    ap.add_argument("--model", default=os.environ.get("MODEL", "Qwen/Qwen2.5-0.5B-Instruct"))
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--doc-words", type=int, default=1500)
    ap.add_argument("--gap", type=float, default=0.2, help="seconds between victim and probe")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--out", default="results.jsonl")
    a = ap.parse_args()

    rng = random.Random(a.seed)
    rows = []
    async with httpx.AsyncClient(timeout=120) as c:
        # warm-up so CUDA graphs / first-request overheads don't pollute trials
        for _ in range(8):
            await ttft(c, a.url, a.model, rand_doc(rng, 50), "warmup")
        for i in range(a.trials):
            prefix = rand_doc(rng, a.doc_words)
            await ttft(c, a.url, a.model, prefix + " Secret: " + rand_doc(rng, 5), "victim")
            await asyncio.sleep(a.gap)
            positive = rng.random() < 0.5
            probe = prefix if positive else rand_doc(rng, a.doc_words)
            t, cached = await ttft(c, a.url, a.model, probe + " Guess:", "attacker")
            rows.append({"trial": i, "positive": positive, "ttft": t,
                         "cached_tokens": cached, "tag": a.tag, "seed": a.seed})

    pos = [r["ttft"] for r in rows if r["positive"]]
    neg = [r["ttft"] for r in rows if not r["positive"]]
    med = lambda xs: sorted(xs)[len(xs) // 2]
    hits = [r for r in rows if r["positive"] and (r["cached_tokens"] or 0) > 100]
    print(json.dumps({"tag": a.tag, "seed": a.seed, "auc": round(auc(pos, neg), 3),
                      "pos_hit_rate": round(len(hits) / max(1, len(pos)), 3),
                      "pos_med_ms": round(1e3 * med(pos), 2),
                      "neg_med_ms": round(1e3 * med(neg), 2)}))
    with open(a.out, "a") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
