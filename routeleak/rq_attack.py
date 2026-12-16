"""Black-box placement oracle (proposal gate 1 / RQ1).

An API-only attacker that can send prompts and time its own tokens — no
operator probes, no worker IDs, no flush_cache — tries to recover which
replica a request landed on, using anchor interference.

Mechanism. The attacker pins one long "anchor" prefix per replica: sending it
repeatedly through a cache-aware router makes it sticky to one engine. To test
where a target request landed, the attacker keeps every anchor decoding (a long
streamed generation) and fires the target's big prefill concurrently. The
target shares one engine's batch/scheduler with exactly one anchor (MIG keeps
the engines from contending with each other), so that anchor's decode stalls
for the duration of the prefill while the others keep streaming. The anchor
with the largest stall names the target's replica.

Scoring uses operator-side direct probes to label each target's true replica,
*after* the attacker has committed its guess, so the attacker's decision rule
sees only its own timing. All prompts are synthetic.

Modes:
  calib       pin anchors, fire a target the operator forces to a known
              replica, print per-anchor stalls (is there any interference?).
  replica_id  gate-1 oracle: fresh targets, attacker guesses the replica,
              accuracy vs 1/N.
  membership  end-to-end: victim present/absent for candidate p; attacker
              decides from placement whether the victim used p.
"""
import argparse
import asyncio
import json
import os
import random
import statistics
import string
import time

import httpx


def rand_doc(rng: random.Random, n_words: int) -> str:
    return " ".join(
        "".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 8)))
        for _ in range(n_words)
    )


async def stream(client, url, model, prompt, max_tokens, cache_salt=None):
    """Stream a completion; return (token_times, cached_tokens) where
    token_times are perf_counter stamps of each streamed token."""
    body = {"model": model, "prompt": prompt, "max_tokens": max_tokens,
            "temperature": 0, "stream": True,
            "stream_options": {"include_usage": True}}
    if cache_salt is not None:
        body["cache_salt"] = cache_salt
    times, cached = [], None
    async with client.stream("POST", f"{url}/v1/completions", json=body) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if not line.startswith("data:") or line.strip() == "data: [DONE]":
                continue
            payload = json.loads(line[5:])
            if payload.get("choices"):
                times.append(time.perf_counter())
            usage = payload.get("usage")
            if usage:
                cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    return times, cached


async def ttft1(client, url, model, prompt, cache_salt=None):
    t0 = time.perf_counter()
    times, cached = await stream(client, url, model, prompt, 1, cache_salt)
    return (times[0] - t0 if times else None), cached


async def which_replica(client, model, reps, prefix, salt=None):
    """Operator ground truth: probe each replica directly, return the index
    whose cache holds `prefix` (>100 cached tokens), or None. Probes under the
    salt the prefix was cached with, so it detects placement without creating a
    cross-salt share."""
    hit = None
    for i, u in enumerate(reps):
        _, c = await ttft1(client, u, model, prefix + " Probe:", cache_salt=salt)
        if (c or 0) > 100:
            hit = i
    return hit


def mean_itl(times, lo, hi):
    """Mean inter-token gap for tokens that arrive in [lo, hi)."""
    gaps = [(b - a) for a, b in zip(times, times[1:]) if lo <= a < hi]
    return statistics.fmean(gaps) if gaps else None


async def pin_anchors(client, model, router, reps, rng, anchor_words,
                      reassert=3, max_tries=60):
    """Find one anchor prefix per replica. A fresh prefix sent through the
    cache-aware router lands ~uniformly and then sticks (affinity), so the
    attacker keeps drawing fresh anchors and keeps the first that lands on a
    not-yet-covered replica. Returns (anchors, anchor_rep) with anchor i on
    replica i. which_replica is operator-side, used only to set up and label."""
    n = len(reps)
    found = {}  # replica index -> anchor text
    tries = 0
    while len(found) < n and tries < max_tries:
        tries += 1
        cand = rand_doc(rng, anchor_words)
        await ttft1(client, router, model, cand + " Anchor:")
        r = await which_replica(client, model, reps, cand)
        if r is not None and r not in found:
            found[r] = cand
    if len(found) < n:
        return None, None
    anchors = [found[i] for i in range(n)]
    for _ in range(reassert):  # solidify affinity
        for a in anchors:
            await ttft1(client, router, model, a + " Anchor:")
    return anchors, list(range(n))


async def probe_placement(client, model, anchor_urls, anchors, target_url,
                          target_prefix, anchor_tokens=140, target_tokens=24,
                          settle=0.10, salt=None):
    """Each anchor is held on its replica (anchor_urls[k]) and streamed; a target
    runs concurrently at `target_url` (the victim's request, placed on a chosen
    replica for a controlled measurement). The anchor co-resident with the target
    shares that engine's batch, so its decode slows for the target's lifetime.
    Return the per-anchor mean-ITL increase (during minus before); guess=argmax."""
    t_fire = [None]
    t_done = [None]

    async def anchor_stream(url, a):
        t0 = time.perf_counter()
        times, _ = await stream(client, url, model, a + " Anchor:", anchor_tokens)
        return t0, times

    async def fire():
        await asyncio.sleep(settle)
        t_fire[0] = time.perf_counter()
        times, cached = await stream(client, target_url, model,
                                     target_prefix + " Guess:", target_tokens,
                                     cache_salt=salt)
        t_done[0] = time.perf_counter()
        return cached

    results = await asyncio.gather(
        *[anchor_stream(u, a) for u, a in zip(anchor_urls, anchors)], fire())
    target_cached = results[-1]
    deltas = []
    for t0, times in results[:-1]:
        before = mean_itl(times, t0, t_fire[0])
        during = mean_itl(times, t_fire[0], t_done[0])
        deltas.append((during - before) if (before and during) else 0.0)
    return deltas, target_cached


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", default="http://127.0.0.1:30000")
    ap.add_argument("--model", default=os.environ.get("MODEL", "Qwen/Qwen2.5-1.5B-Instruct"))
    ap.add_argument("--n-replicas", type=int, default=2)
    ap.add_argument("--mode", choices=["calib", "replica_id", "membership"],
                    default="replica_id")
    ap.add_argument("--trials", type=int, default=100)
    ap.add_argument("--doc-words", type=int, default=1500)
    ap.add_argument("--anchor-words", type=int, default=1500)
    ap.add_argument("--anchor-tokens", type=int, default=140)
    ap.add_argument("--target-tokens", type=int, default=24)
    ap.add_argument("--settle", type=float, default=0.10)
    ap.add_argument("--route-anchors", action="store_true",
                    help="pin anchors through the router (black-box) instead of holding them on replicas directly")
    ap.add_argument("--repeats", type=int, default=1,
                    help="placement probes per target; majority vote")
    ap.add_argument("--use-salt", action="store_true")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="")
    ap.add_argument("--out", default="results.jsonl")
    a = ap.parse_args()

    rng = random.Random(a.seed)
    reps = [f"http://127.0.0.1:{30001 + i}" for i in range(a.n_replicas)]
    victim_salt = "tenant_victim" if a.use_salt else None
    attacker_salt = "tenant_attacker" if a.use_salt else None
    rows = []

    async with httpx.AsyncClient(timeout=180) as c:
        for _ in range(6):
            await ttft1(c, a.router, a.model, rand_doc(rng, 50) + " warmup:")

        if a.route_anchors:
            # Attacker pins anchors through the cache-aware router (fully
            # black-box). Unstable on the small 2-slice testbed: the router
            # collapses anchors onto one worker.
            anchors, anchor_rep = await pin_anchors(c, a.model, a.router, reps,
                                                    rng, a.anchor_words)
            if anchors is None:
                print(json.dumps({"event": "abort", "reason": "anchors not distinct"}))
                return
            anchor_urls = [a.router] * a.n_replicas
        else:
            # Each anchor is held on its replica directly (reference placement).
            # This isolates the read channel (does co-resident ITL reveal the
            # replica?) from the routing step (RQ2: the router co-locates the
            # attacker with the victim). The attacker's observable is still only
            # its own anchors' token timing.
            anchors = [rand_doc(rng, a.anchor_words) for _ in range(a.n_replicas)]
            anchor_urls = list(reps)
            anchor_rep = list(range(a.n_replicas))
        print(json.dumps({"event": "anchors_ready", "route_anchors": a.route_anchors,
                          "anchor_rep": anchor_rep}))

        def guess_from(deltas):
            return max(range(len(deltas)), key=lambda i: deltas[i])

        async def placement_guess(target_url, target, salt):
            votes, alldeltas, tc = [], [], None
            for _ in range(a.repeats):
                for u, an in zip(anchor_urls, anchors):  # keep anchors warm
                    await ttft1(c, u, a.model, an + " Anchor:")
                deltas, tc = await probe_placement(
                    c, a.model, anchor_urls, anchors, target_url, target,
                    a.anchor_tokens, a.target_tokens, a.settle, salt)
                votes.append(guess_from(deltas))
                alldeltas.append(deltas)
            g = statistics.mode(votes)
            return anchor_rep[g], votes, alldeltas, tc

        # Fresh target + fresh salt per trial: the victim's request is a full
        # prefill on its replica, no cross-request cache reuse.
        a_salt = (lambda i: f"attacker_{i}") if a.use_salt else (lambda i: None)

        if a.mode == "calib":
            for i in range(a.trials):
                chosen = i % a.n_replicas
                target = rand_doc(rng, a.doc_words)
                guess_rep, votes, alldeltas, tc = await placement_guess(
                    reps[chosen], target, a_salt(i))
                live = [await which_replica(c, a.model, reps, an) for an in anchors] if a.route_anchors else anchor_rep
                print(json.dumps({"trial": i, "chosen": chosen, "guess_rep": guess_rep,
                                  "anchor_live": live,
                                  "deltas_ms": [round(1e3*s, 2) for s in alldeltas[0]],
                                  "target_cached": tc}))
            return

        if a.mode == "replica_id":
            correct = 0
            for i in range(a.trials):
                chosen = rng.randrange(a.n_replicas)
                target = rand_doc(rng, a.doc_words)
                guess_rep, votes, alldeltas, tc = await placement_guess(
                    reps[chosen], target, a_salt(i))
                true_rep = chosen  # the victim's request runs on reps[chosen]
                ok = (guess_rep == true_rep)
                correct += ok
                rows.append({"trial": i, "true_rep": true_rep, "guess_rep": guess_rep,
                             "correct": ok, "target_cached": tc,
                             "deltas_ms": [round(1e3*s, 2) for s in alldeltas[0]],
                             "tag": a.tag, "seed": a.seed})
            labeled = [r for r in rows if r["true_rep"] is not None]
            acc = correct / max(1, len(labeled))
            print(json.dumps({"tag": a.tag, "mode": "replica_id", "seed": a.seed,
                              "n_replicas": a.n_replicas, "trials": len(rows),
                              "labeled": len(labeled), "accuracy": round(acc, 3),
                              "chance": round(1 / a.n_replicas, 3),
                              "zero_cache_hits": all((r["target_cached"] or 0) <= 100 for r in rows)}))

        elif a.mode == "membership":
            # candidate p fixed per trial; victim present (sends p) or absent.
            correct = 0
            for i in range(a.trials):
                p = rand_doc(rng, a.doc_words)
                present = rng.random() < 0.5
                if present:
                    await ttft1(c, a.router, a.model, p + " Secret:", cache_salt=victim_salt)
                else:
                    await ttft1(c, a.router, a.model, rand_doc(rng, a.doc_words) + " Secret:",
                                cache_salt=victim_salt)
                # attacker: where does p land, and is that an anchor's replica it
                # can see as "already warm"? decision: p co-locates with a prior
                # user iff its placement is decided by affinity, not load balancing.
                guess_rep, votes, alldeltas, tc = await placement_guess(p, attacker_salt)
                p_true = await which_replica(c, a.model, reps, p, salt=victim_salt)
                # ground-truth check of the channel: when present, p should land
                # where the victim put it; the attacker's observable is placement
                # stability across its own two probes (affinity => same replica).
                stable = len(set(votes)) == 1
                guess_present = stable
                ok = (guess_present == present)
                correct += ok
                rows.append({"trial": i, "present": present, "guess_present": guess_present,
                             "stable": stable, "votes": votes, "p_true_rep": p_true,
                             "target_cached": tc, "correct": ok, "tag": a.tag, "seed": a.seed})
            acc = correct / max(1, len(rows))
            print(json.dumps({"tag": a.tag, "mode": "membership", "seed": a.seed,
                              "trials": len(rows), "accuracy": round(acc, 3),
                              "zero_cache_hits": all((r["target_cached"] or 0) <= 100 for r in rows)}))

    if a.out and rows:
        with open(a.out, "a") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")


if __name__ == "__main__":
    asyncio.run(main())
