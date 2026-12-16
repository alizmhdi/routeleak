"""Black-box CONTENTION oracle: prefix membership through a salt-blind router,
with the engine's cache_salt correctly honored (no cross-tenant cache hit possible).

Threat model: victim tenant (salt A) uses ONE of K known candidate prefixes. The
attacker (salt B, its own TTFT only) cannot hit the victim's cache -- the salt
partitions it. But the ROUTER keys affinity on prefix text and ignores the salt
(Ray Serve PrefixCacheAffinityRouter, AIBrix prefix-cache, sglang-router 0.3.2),
so it still sends the attacker's probe for the victim's prefix to the VICTIM'S
replica. The attacker makes placement observable through contention:

  1. ANCHOR: the attacker streams prefill-heavy requests that share one fresh
     anchor prefix L. Prefix affinity pins them all to one replica R_L, keeping it
     busy (concurrency stays below the router's imbalance threshold, so prefix
     routing stays on). The anchors also inflate R_L's prefix tree, so prefixes the
     router has never seen fall back to the OTHER (smallest-tree, idle) replica.
  2. PROBE: the attacker sends each candidate (+ fresh nonce) under its own salt
     and measures TTFT. Every probe is a cache MISS (cold prefill), so the only
     difference is WHERE it runs:
        candidate the victim used, victim's replica == R_L -> busy replica -> SLOW
        candidate the victim used, victim's replica != R_L -> idle -> fast
        candidate never used                               -> fallback, idle -> fast
     guess = argmax TTFT.
  Expected (N replicas): detect when R_v == R_L (prob ~1/N), else ~chance.

Ground truth (operator-side, for analysis only): every request carries an
X-Request-ID; --ray-log-dir maps IDs to the replica that served them.

Controls: --no-anchor (no contention -> accuracy should collapse to ~1/K, proving
the salt really blocks the cache-hit channel), and Ray's default router.
"""
import argparse
import asyncio
import glob
import json
import os
import random
import re
import statistics
import string
import time

import httpx


def rand_words(rng, n):
    return " ".join("".join(rng.choices(string.ascii_lowercase, k=rng.randint(4, 9)))
                    for _ in range(n))


async def ttft(c, url, model, text, salt, rid, max_tokens=1):
    body = {"model": model, "prompt": text, "max_tokens": max_tokens,
            "temperature": 0, "stream": True, "cache_salt": salt}
    t0 = time.perf_counter()
    first = None
    async with c.stream("POST", f"{url}/v1/completions", json=body,
                        headers={"X-Request-ID": rid}) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if line.startswith("data:") and "[DONE]" not in line and first is None:
                first = time.perf_counter() - t0
    return first


async def anchor_worker(c, url, model, anchor_prefix, words, max_tokens, salt, rng,
                        stop, tag, counter, fresh_salt):
    i = 0
    while not stop.is_set():
        text = anchor_prefix + " " + rand_words(rng, words)
        # A fresh salt per anchor keeps every anchor a full cold prefill at the
        # engine (no self-hit on the shared anchor prefix), while the salt-blind
        # router still pins all of them to the same replica by prefix text.
        s = f"{salt}-{rng.getrandbits(32):x}" if fresh_salt else salt
        try:
            await ttft(c, url, model, text, s, f"{tag}-{i}", max_tokens)
        except Exception:
            await asyncio.sleep(0.05)
        i += 1
        counter[0] += 1


async def run(a):
    rng = random.Random(a.seed)
    records = []
    limits = httpx.Limits(max_connections=64, max_keepalive_connections=64)
    async with httpx.AsyncClient(timeout=180, limits=limits) as c:
        for _ in range(4):  # warm CUDA graphs / connections
            await ttft(c, a.url, a.model, rand_words(rng, 60), "warm", f"warm-{_}")
        # attacker's own idle cold baseline for a candidate-length prefix
        base = statistics.median([await ttft(c, a.url, a.model, rand_words(rng, a.words),
                                             f"base-{i}", f"{a.tag}-base{i}")
                                  for i in range(5)])
        print(f"# idle cold baseline {1e3 * base:.1f} ms", flush=True)
        for t in range(a.trials):
            run_tag = f"{a.tag}t{t}"
            victim_salt = f"victim-{rng.getrandbits(48):x}"
            attacker_salt = f"attacker-{rng.getrandbits(48):x}"
            cands = [rand_words(rng, a.words) for _ in range(a.candidates)]
            victim = rng.randrange(a.candidates)

            # victim uses its prefix (2nd call should be a warm self-hit: sanity)
            v1 = await ttft(c, a.url, a.model, cands[victim] + " Q: " + rand_words(rng, 4),
                            victim_salt, f"{run_tag}-victim-0")
            v2 = await ttft(c, a.url, a.model, cands[victim] + " Q: " + rand_words(rng, 4),
                            victim_salt, f"{run_tag}-victim-1")
            await asyncio.sleep(a.gap)

            # attacker contention anchor
            stop = asyncio.Event()
            counter = [0]
            tasks = []
            canaries, gate_s = 0, 0.0
            if not a.no_anchor:
                anchor_prefix = rand_words(rng, a.anchor_prefix_words)
                # seed the anchor alone first so affinity pins later anchors to it
                await ttft(c, a.url, a.model, anchor_prefix + " " + rand_words(rng, 8),
                           attacker_salt, f"{run_tag}-anchor-seed")
                tasks = [asyncio.create_task(anchor_worker(
                    c, a.url, a.model, anchor_prefix, a.anchor_words, a.anchor_max_tokens,
                    attacker_salt, random.Random(rng.random()), stop,
                    f"{run_tag}-anchor{w}", counter, not a.anchor_same_salt))
                    for w in range(a.anchor_conc)]
                await asyncio.sleep(a.ramp)
                # Canary gating (black-box): the router sends never-seen prefixes to
                # the smallest-prefix-tree replica. Wait until fresh random canaries
                # come back fast (= idle replica) several times in a row, i.e. the
                # anchors have inflated the busy replica's tree past the other one.
                streak, canaries, t_gate = 0, 0, time.perf_counter()
                while streak < a.canary_streak and \
                        time.perf_counter() - t_gate < a.canary_timeout:
                    ct = await ttft(c, a.url, a.model, rand_words(rng, a.words),
                                    f"{attacker_salt}-c{canaries}",
                                    f"{run_tag}-canary{canaries}")
                    canaries += 1
                    streak = streak + 1 if ct < a.canary_factor * base else 0
                gate_s = time.perf_counter() - t_gate

            # R interleaved rounds; each repeat uses a FRESH attacker salt so it is a
            # cold miss even on the attacker's own earlier probe of that candidate.
            samples = [[] for _ in range(a.candidates)]
            for r in range(a.repeats):
                order = list(range(a.candidates))
                rng.shuffle(order)
                for k in order:
                    samples[k].append(await ttft(
                        c, a.url, a.model, cands[k] + " Guess: " + rand_words(rng, 4),
                        f"{attacker_salt}-p{r}-{rng.getrandbits(32):x}",
                        f"{run_tag}-probe{k}r{r}"))
                    await asyncio.sleep(a.probe_gap)
            times = [statistics.median(s) for s in samples]

            stop.set()
            if tasks:
                await asyncio.gather(*tasks, return_exceptions=True)
            await asyncio.sleep(a.drain)

            ranked = sorted(range(a.candidates), key=lambda k: -times[k])  # slowest first
            others = [times[k] for k in range(a.candidates) if k != victim]
            rec = {"trial": t, "victim": victim, "guess": ranked[0],
                   "correct": ranked[0] == victim, "victim_rank_slowest": ranked.index(victim),
                   "victim_ttft": times[victim], "others_med": statistics.median(others),
                   "others_max": max(others), "victim_prime_ttft": [v1, v2],
                   "samples": samples, "canaries": canaries, "gate_s": round(gate_s, 2),
                   "anchors_done": counter[0], "run_tag": run_tag}
            records.append(rec)
            print(json.dumps({k: (round(v, 4) if isinstance(v, float) else v)
                              for k, v in rec.items()
                              if k not in ("victim_prime_ttft", "samples")}),
                  flush=True)
    return records


def ray_placement(log_dir, records):
    """Map X-Request-IDs to the Ray Serve replica log file that served them."""
    files = [f for f in glob.glob(os.path.join(log_dir, "**", "replica_*.log"), recursive=True)
             if "LLMRouter" not in f and "Ingress" not in f and "OpenAi" not in f]
    where = {}
    pat = re.compile(r"(\S+t\d+-(?:victim-\d|anchor\d+-\d+|anchor-seed|probe\d+r\d+))")
    for f in files:
        rep = os.path.basename(f)
        with open(f, errors="replace") as fh:
            for line in fh:
                for m in pat.findall(line):
                    where.setdefault(m, rep)
    for r in records:
        tag = r["run_tag"]
        rv = where.get(f"{tag}-victim-0")
        anchors = [v for k, v in where.items() if k.startswith(f"{tag}-anchor")]
        rl = max(set(anchors), key=anchors.count) if anchors else None
        r["victim_replica"], r["anchor_replica"] = rv, rl
        r["anchor_purity"] = (anchors.count(rl) / len(anchors)) if anchors else None
        r["victim_probe_replica"] = where.get(f"{tag}-probe{r['victim']}r0")
        r["colocated"] = (rv is not None and rv == rl)
        # unused-candidate probes that landed on the anchor (busy) replica = noise
        unused = [v for k, v in where.items()
                  if k.startswith(f"{tag}-probe") and not k.startswith(
                      f"{tag}-probe{r['victim']}r")]
        r["unused_probes_located"] = len(unused)
        r["unused_on_anchor"] = sum(v == rl for v in unused) if rl else None
    return len(files), len(where)


def summarize(records, K):
    n = len(records)
    acc = sum(r["correct"] for r in records) / n
    out = {"trials": n, "K": K, "top1_accuracy": round(acc, 3), "chance": round(1 / K, 3),
           "mean_victim_rank_slowest": round(statistics.mean(r["victim_rank_slowest"]
                                                             for r in records), 2),
           "victim_ttft_med_ms": round(1e3 * statistics.median(r["victim_ttft"]
                                                               for r in records), 1),
           "others_med_ms": round(1e3 * statistics.median(r["others_med"] for r in records), 1),
           "victim_self_hit_ms": round(1e3 * statistics.median(r["victim_prime_ttft"][1]
                                                               for r in records), 1),
           "victim_cold_ms": round(1e3 * statistics.median(r["victim_prime_ttft"][0]
                                                           for r in records), 1)}
    if any("colocated" in r for r in records):
        co = [r for r in records if r.get("colocated")]
        nco = [r for r in records if r.get("victim_replica") and not r.get("colocated")]
        out["colocated_trials"] = len(co)
        out["acc_when_colocated"] = round(sum(r["correct"] for r in co) / len(co), 3) if co else None
        out["acc_when_not_colocated"] = (round(sum(r["correct"] for r in nco) / len(nco), 3)
                                         if nco else None)
        purities = [r["anchor_purity"] for r in records if r.get("anchor_purity") is not None]
        out["anchor_purity_med"] = round(statistics.median(purities), 3) if purities else None
        vp = [r for r in records if r.get("victim_probe_replica")]
        out["probe_followed_victim"] = (round(sum(r["victim_probe_replica"] == r["victim_replica"]
                                                  for r in vp) / len(vp), 3) if vp else None)
        tot = sum(r.get("unused_probes_located") or 0 for r in records)
        bad = sum(r.get("unused_on_anchor") or 0 for r in records)
        out["unused_probes_on_anchor_frac"] = round(bad / tot, 3) if tot else None
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--model", default="qwen")
    ap.add_argument("--candidates", type=int, default=10)
    ap.add_argument("--trials", type=int, default=20)
    ap.add_argument("--words", type=int, default=800, help="candidate prefix length (words)")
    ap.add_argument("--anchor-conc", type=int, default=6,
                    help="concurrent anchors; keep < Ray imbalanced_threshold (10)")
    ap.add_argument("--anchor-prefix-words", type=int, default=300)
    ap.add_argument("--anchor-words", type=int, default=600, help="fresh suffix per anchor")
    ap.add_argument("--anchor-max-tokens", type=int, default=16)
    ap.add_argument("--ramp", type=float, default=2.0)
    ap.add_argument("--gap", type=float, default=0.3)
    ap.add_argument("--probe-gap", type=float, default=0.05)
    ap.add_argument("--drain", type=float, default=1.5)
    ap.add_argument("--repeats", type=int, default=3,
                    help="probes per candidate (fresh attacker salt each); score=median")
    ap.add_argument("--anchor-same-salt", action="store_true",
                    help="reuse one salt for all anchors (weaker: engine self-hits L)")
    ap.add_argument("--canary-streak", type=int, default=3)
    ap.add_argument("--canary-factor", type=float, default=1.4,
                    help="canary counts as 'fast' if TTFT < factor * idle baseline")
    ap.add_argument("--canary-timeout", type=float, default=40.0)
    ap.add_argument("--no-anchor", action="store_true", help="control: no contention")
    ap.add_argument("--ray-log-dir", default="", help="operator ground truth (optional)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="co")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    records = asyncio.run(run(a))
    if a.ray_log_dir:
        time.sleep(2)
        nf, nids = ray_placement(a.ray_log_dir, records)
        print(f"# ground truth: {nf} replica logs, {nids} tagged requests located")
    summary = summarize(records, a.candidates)
    summary["mode"] = "no-anchor" if a.no_anchor else "anchor"
    print("SUMMARY " + json.dumps(summary))
    if a.out:
        with open(a.out, "w") as f:
            json.dump({"args": vars(a), "summary": summary, "records": records}, f, indent=1)


if __name__ == "__main__":
    main()
