"""Cross-tenant ACTIVITY oracle through a cache-aware router -- survives CORRECT salting.

This is the exploit that works even when `cache_salt` is honored end-to-end. It does
NOT use the prefix-cache *content* (that channel is closed by a correct salt); it uses
GPU/batch *contention* on a co-located replica.

Threat model (realistic, multi-tenant):
  * Many tenants share a common, public system prompt P (a very common deployment:
    a shared app/system preamble) and each sets its OWN per-tenant `cache_salt` for
    isolation. The salt correctly stops cache sharing -- a probe with the attacker's
    salt is ALWAYS a cold prefill, never a hit on the victim's cached P.
  * BUT a cache-aware router keys replica affinity on the prefix TEXT and ignores the
    salt (ReplicaScope). So every tenant using P is routed to the SAME replica R_P.
    The attacker, by also using P, is deterministically CO-RESIDENT with the victim.
  * The attacker cannot read the victim's cache, but it shares R_P's GPU. When the
    victim is actively generating on R_P, the attacker's own probe (its own salt,
    a cold 1-token request) is delayed by batch/compute contention -> higher TTFT.
    => the attacker learns the victim's activity (request volume / timing) across the
       tenant boundary, defeating the isolation the salt was supposed to provide.

What we measure (black-box: attacker sees only its own TTFT):
  Interleaved randomized rounds. Each round the victim is ACTIVE (floods P with heavy
  generation under the victim salt) or IDLE, chosen by a coin flip. In each round the
  attacker fires TWO probes under FRESH attacker salts (cache miss, guaranteed):
     * SHARED  : probe uses the victim's prefix P  -> co-resident with the victim (R_P)
     * FRESH   : probe uses a brand-new prefix     -> router sends it to the idle /
                 least-loaded OTHER replica -> NON-co-resident (built-in control)
  The oracle = can the attacker tell ACTIVE from IDLE from the SHARED probe's TTFT?
  Reported as ROC-AUC and best-threshold balanced accuracy.

Controls proving the signal is specifically CO-RESIDENCY and not global load / cache:
  1. FRESH probe AUC should be ~0.5: a non-co-resident probe cannot see the victim.
  2. idle-time SHARED vs FRESH TTFT are ~equal: confirms the salt kills any cache hit
     (if SHARED were hitting P's cache it would be far faster even when idle).
  3. Run under --policy round_robin (launcher): affinity is gone, the SHARED probe is
     no longer pinned to R_P, so even its AUC collapses.

Optional operator ground truth (analysis only, not used by the attacker): poll each
engine's Prometheus /metrics (--metrics u1,u2) to confirm the load actually concentrated
on one replica and that probes were cold.
"""
import argparse
import asyncio
import json
import math
import random
import statistics
import string
import time

import httpx


def rand_doc(rng, n):
    return " ".join("".join(rng.choices(string.ascii_lowercase, k=rng.randint(4, 9)))
                    for _ in range(n))


# COMPLETE switches every request from "close at the first stream event" (the default,
# as in all earlier runs) to "read the stream to [DONE]": victims then finish their
# max_tokens generations, and a probe's time is its full 1-token completion, counted only
# if a generated token actually arrived. Set from --complete in main().
COMPLETE = False
HEADERS = {}  # extra request headers for every client (--header), e.g. AIBrix routing-strategy


async def ttft(c, url, model, prompt, salt, max_tokens=1):
    """Default: time to the first nonterminal stream event of a streamed completion.
    With COMPLETE: time until [DONE], or None if no generated text arrived."""
    body = {"model": model, "prompt": prompt, "max_tokens": max_tokens,
            "temperature": 0, "stream": True, "cache_salt": salt}
    t0 = time.perf_counter()
    got_text = False
    async with c.stream("POST", f"{url}/v1/completions", json=body) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if not line.startswith("data:"):
                continue
            if "[DONE]" in line:
                if COMPLETE:
                    return (time.perf_counter() - t0) if got_text else None
                continue
            if not COMPLETE:
                return time.perf_counter() - t0
            try:
                chunk = json.loads(line[5:].strip())
                if any(ch.get("text") for ch in chunk.get("choices", [])):
                    got_text = True
            except ValueError:
                pass
    return None


def atk_salt(a, rng):
    """Fresh attacker salt per probe (default), or one fixed tenant salt (--attacker-salt).
    The RNG is consumed either way so a seed yields the same victim schedule."""
    fresh = f"atk-{rng.getrandbits(48):x}"
    return a.attacker_salt or fresh


async def victim_worker(c, url, model, prefix, salt, words, max_tokens, rng, stop):
    """Victim tenant: sustained generation on the shared prefix P (fresh suffix each
    request = real prefill work; moderate decode = sustained GPU occupancy)."""
    i = 0
    while not stop.is_set():
        prompt = prefix + " " + rand_doc(rng, words)
        try:
            await ttft(c, url, model, prompt, salt, max_tokens)
        except Exception:
            await asyncio.sleep(0.02)
        i += 1
    return i


async def noise_worker(c, url, model, words, max_tokens, rng, stop):
    """Background tenant(s): generation on FRESH random prefixes each request, so the
    router scatters them across replicas -> realistic ambient cluster load the attacker
    must see through. Runs for the whole experiment (not round-gated)."""
    while not stop.is_set():
        prompt = "NOISE/" + rand_doc(rng, words)
        salt = f"noise-{rng.getrandbits(48):x}"
        try:
            await ttft(c, url, model, prompt, salt, max_tokens)
        except Exception:
            await asyncio.sleep(0.02)
        await asyncio.sleep(rng.uniform(0, 0.05))


def auc(labels, scores):
    """ROC-AUC that a HIGHER score predicts label True (victim active)."""
    pos = [s for l, s in zip(labels, scores) if l and s is not None]
    neg = [s for l, s in zip(labels, scores) if (not l) and s is not None]
    if not pos or not neg:
        return float("nan")
    wins = sum((1.0 if p > n else 0.5 if p == n else 0.0) for p in pos for n in neg)
    return wins / (len(pos) * len(neg))


def auc_ci(labels, scores, n_boot=2000, seed=0):
    """Bootstrap 95% CI for the AUC (resample paired (label,score) rows)."""
    rows = [(l, s) for l, s in zip(labels, scores) if s is not None]
    if len(rows) < 4:
        return (float("nan"), float("nan"))
    rng = random.Random(seed)
    boots = []
    n = len(rows)
    for _ in range(n_boot):
        samp = [rows[rng.randrange(n)] for _ in range(n)]
        a = auc([l for l, _ in samp], [s for _, s in samp])
        if a == a:  # not nan
            boots.append(a)
    if not boots:
        return (float("nan"), float("nan"))
    boots.sort()
    lo = boots[int(0.025 * len(boots))]
    hi = boots[int(0.975 * len(boots)) - 1]
    return (round(lo, 3), round(hi, 3))


def best_bal_acc(labels, scores):
    """Balanced accuracy of the best single TTFT threshold (predict active if >= th)."""
    xs = [(s, l) for s, l in zip(scores, labels) if s is not None]
    if not xs:
        return float("nan"), float("nan")
    pos = sum(1 for _, l in xs if l)
    neg = len(xs) - pos
    if pos == 0 or neg == 0:
        return float("nan"), float("nan")
    best, best_th = 0.0, None
    for th, _ in sorted(xs):
        tp = sum(1 for s, l in xs if l and s >= th)
        tn = sum(1 for s, l in xs if (not l) and s < th)
        ba = 0.5 * (tp / pos + tn / neg)
        if ba > best:
            best, best_th = ba, th
    return best, best_th


async def metrics_running(c, murls):
    """Sum of num_requests_running across engines + per-engine list (ground truth)."""
    per = []
    for u in murls:
        val = 0.0
        try:
            txt = (await c.get(u, timeout=2)).text
            for line in txt.splitlines():
                if line.startswith("vllm:num_requests_running"):
                    val = float(line.rsplit(" ", 1)[-1])
                    break
        except Exception:
            pass
        per.append(val)
    return per


async def run(a):
    rng = random.Random(a.seed)
    murls = [u for u in a.metrics.split(",") if u]
    rows = []
    # Separate clients so the victim's load does not contend with the attacker's probe
    # at the CLIENT (connection pool); any contention we measure is then server-side.
    vlim = httpx.Limits(max_connections=128, max_keepalive_connections=128)
    alim = httpx.Limits(max_connections=8, max_keepalive_connections=8)
    async with httpx.AsyncClient(timeout=180, limits=vlim, headers=HEADERS) as cv, \
               httpx.AsyncClient(timeout=180, limits=alim, headers=HEADERS) as ca:
        # Shared public prefix P (what every tenant of this app sends).
        P = "SYSTEM/" + rand_doc(rng, a.prefix_words)
        # warm + teach the router the P->replica affinity
        for i in range(5):
            await ttft(ca, a.url, a.model, rand_doc(rng, 40), f"warm{i}")
        for i in range(3):
            await ttft(ca, a.url, a.model, P + " " + rand_doc(rng, 6), f"prime-{i}")

        # Optional ambient background load from OTHER tenants (robustness).
        noise_stop = asyncio.Event()
        noise_tasks = [asyncio.create_task(noise_worker(
            cv, a.url, a.model, a.victim_words, a.victim_max_tokens,
            random.Random(rng.random()), noise_stop)) for _ in range(a.noise_conc)]

        for t in range(a.rounds):
            active = rng.random() < a.active_prob
            vsalt = f"victim-{rng.getrandbits(48):x}"
            stop = asyncio.Event()
            workers = []
            if active:
                workers = [asyncio.create_task(victim_worker(
                    cv, a.url, a.model, P, vsalt, a.victim_words, a.victim_max_tokens,
                    random.Random(rng.random()), stop)) for _ in range(a.victim_conc)]
                await asyncio.sleep(a.ramp)  # let the batch fill up

            busy = await metrics_running(ca, murls) if murls else None

            # Two probes under FRESH attacker salts (guaranteed cache misses): the
            # co-resident SHARED probe (prefix P) and the NON-co-resident FRESH probe.
            shared_prompt = P + " Q: " + rand_doc(rng, 4)
            fresh_prompt = "FRESH/" + rand_doc(rng, a.prefix_words) + " Q: " + rand_doc(rng, 4)
            probes = [("shared", shared_prompt), ("fresh", fresh_prompt)]
            rng.shuffle(probes)
            tt = {}
            for kind, prompt in probes:
                tt[kind] = await ttft(ca, a.url, a.model, prompt, atk_salt(a, rng))
                await asyncio.sleep(a.probe_gap)

            stop.set()
            if workers:
                await asyncio.gather(*workers, return_exceptions=True)
            await asyncio.sleep(a.drain)

            row = {"t": t, "active": active,
                   "shared_ms": round(1e3 * tt["shared"], 1) if tt["shared"] else None,
                   "fresh_ms": round(1e3 * tt["fresh"], 1) if tt["fresh"] else None,
                   "busy": busy}
            rows.append(row)
            print(json.dumps(row), flush=True)

        noise_stop.set()
        if noise_tasks:
            await asyncio.gather(*noise_tasks, return_exceptions=True)
    return rows, P


async def run_membership(a):
    """MEMBERSHIP under a correct salt, via contention: the victim continuously uses ONE
    of K known candidate prefixes (its salt). The salt-blind router pins that prefix to
    one replica and keeps it busy; the attacker probes every candidate under FRESH salts
    (all cache misses), and the victim's candidate -- routed to the busy replica -- is
    the SLOWEST. guess = argmax TTFT. This recovers *which prompt* the victim runs, with
    the cache-content channel fully closed by the salt."""
    rng = random.Random(a.seed)
    murls = [u for u in a.metrics.split(",") if u]
    # --candidate-file: draw the K candidates of each trial from a pool of real prompts
    # (JSON {"prompts": [...]}) instead of random words; probes and victim suffixes as before.
    pool = json.load(open(a.candidate_file))["prompts"] if a.candidate_file else None
    recs = []
    vlim = httpx.Limits(max_connections=128, max_keepalive_connections=128)
    alim = httpx.Limits(max_connections=8, max_keepalive_connections=8)
    async with httpx.AsyncClient(timeout=180, limits=vlim, headers=HEADERS) as cv, \
               httpx.AsyncClient(timeout=180, limits=alim, headers=HEADERS) as ca:
        for i in range(5):
            await ttft(ca, a.url, a.model, rand_doc(rng, 40), f"warm{i}")
        noise_stop = asyncio.Event()
        noise_tasks = [asyncio.create_task(noise_worker(
            cv, a.url, a.model, a.victim_words, a.victim_max_tokens,
            random.Random(rng.random()), noise_stop)) for _ in range(a.noise_conc)]

        for t in range(a.rounds):
            if pool:
                cands = rng.sample(pool, a.candidates)
            else:
                cands = ["CAND/" + rand_doc(rng, a.prefix_words) for _ in range(a.candidates)]
            victim = rng.randrange(a.candidates)
            vsalt = f"victim-{rng.getrandbits(48):x}"
            stop = asyncio.Event()
            workers = []
            if not a.no_victim_load:
                workers = [asyncio.create_task(victim_worker(
                    cv, a.url, a.model, cands[victim], vsalt, a.victim_words,
                    a.victim_max_tokens, random.Random(rng.random()), stop))
                    for _ in range(a.victim_conc)]
            else:
                # control: victim merely primes its candidate once (router learns it) but
                # does not keep it busy -> no contention + salt blocks cache -> chance.
                await ttft(cv, a.url, a.model, cands[victim] + " x", vsalt)
            await asyncio.sleep(a.ramp)

            busy = await metrics_running(ca, murls) if murls else None
            order = list(range(a.candidates))
            rng.shuffle(order)
            times = [None] * a.candidates
            for k in order:
                times[k] = await ttft(ca, a.url, a.model, cands[k] + " Guess: " + rand_doc(rng, 4),
                                      atk_salt(a, rng))
                await asyncio.sleep(a.probe_gap)

            stop.set()
            if workers:
                await asyncio.gather(*workers, return_exceptions=True)
            await asyncio.sleep(a.drain)

            valid = [(k, times[k]) for k in range(a.candidates) if times[k] is not None]
            ranked = sorted(valid, key=lambda kv: -kv[1])  # slowest first
            guess = ranked[0][0] if ranked else -1
            vrank = [k for k, _ in ranked].index(victim) if any(k == victim for k, _ in valid) else None
            rec = {"t": t, "victim": victim, "guess": guess, "correct": guess == victim,
                   "victim_rank_slowest": vrank,
                   "victim_ms": round(1e3 * times[victim], 1) if times[victim] else None,
                   "others_med_ms": round(1e3 * statistics.median(
                       [times[k] for k in range(a.candidates) if k != victim and times[k]]), 1)
                       if any(times[k] for k in range(a.candidates) if k != victim) else None,
                   "busy": busy}
            recs.append(rec)
            print(json.dumps(rec), flush=True)

        noise_stop.set()
        if noise_tasks:
            await asyncio.gather(*noise_tasks, return_exceptions=True)
    return recs


async def run_covert(a):
    """COVERT CHANNEL across the tenant boundary, salt honored. A colluding sender (victim
    tenant) transmits a known bitstring: in each fixed-length slot it floods the shared
    prefix P for bit=1 or stays idle for bit=0. The receiver (attacker, co-resident via P)
    probes P once per slot and decodes bit = (TTFT > threshold). Slots are constant-length
    regardless of the bit, so the only leak is contention. Reports BER, raw bitrate, and
    effective capacity = rate * (1 - H2(BER))."""
    rng = random.Random(a.seed)
    vlim = httpx.Limits(max_connections=128, max_keepalive_connections=128)
    alim = httpx.Limits(max_connections=8, max_keepalive_connections=8)
    bits = [rng.randrange(2) for _ in range(a.rounds)]
    async with httpx.AsyncClient(timeout=180, limits=vlim, headers=HEADERS) as cv, \
               httpx.AsyncClient(timeout=180, limits=alim, headers=HEADERS) as ca:
        P = "SYSTEM/" + rand_doc(rng, a.prefix_words)
        for i in range(5):
            await ttft(ca, a.url, a.model, rand_doc(rng, 40), f"warm{i}")
        for i in range(3):
            await ttft(ca, a.url, a.model, P + " " + rand_doc(rng, 6), f"prime-{i}")

        async def slot(bit):
            stop = asyncio.Event()
            workers = []
            if bit:
                workers = [asyncio.create_task(victim_worker(
                    cv, a.url, a.model, P, f"snd-{rng.getrandbits(48):x}", a.victim_words,
                    a.victim_max_tokens, random.Random(rng.random()), stop))
                    for _ in range(a.victim_conc)]
            await asyncio.sleep(a.ramp)
            tt = await ttft(ca, a.url, a.model, P + " Q: " + rand_doc(rng, 4),
                            f"rcv-{rng.getrandbits(48):x}")
            stop.set()
            if workers:
                await asyncio.gather(*workers, return_exceptions=True)
            await asyncio.sleep(a.drain)
            return (tt or 0) * 1e3

        # calibration preamble: 3 idle + 3 active -> threshold at midpoint
        cal_idle = statistics.median([await slot(0) for _ in range(3)])
        cal_busy = statistics.median([await slot(1) for _ in range(3)])
        thr = 0.5 * (cal_idle + cal_busy)

        t0 = time.perf_counter()
        rx = []
        for b in bits:
            ms = await slot(b)
            rx.append(1 if ms > thr else 0)
        elapsed = time.perf_counter() - t0
    errors = sum(1 for b, r in zip(bits, rx) if b != r)
    ber = errors / len(bits)
    rate = len(bits) / elapsed
    cap = rate * (1 - (lambda p: 0.0 if p in (0, 1) else
                       -p * math.log2(p) - (1 - p) * math.log2(1 - p))(ber))
    return {"tag": a.tag, "mode": "covert", "n_bits": len(bits), "errors": errors,
            "ber": round(ber, 4), "raw_bitrate_bps": round(rate, 3),
            "effective_capacity_bps": round(cap, 3),
            "cal_idle_ms": round(cal_idle, 1), "cal_busy_ms": round(cal_busy, 1),
            "threshold_ms": round(thr, 1), "elapsed_s": round(elapsed, 1)}


def summarize_membership(recs, K, tag):
    n = len(recs)
    acc = sum(r["correct"] for r in recs) / n if n else float("nan")
    ranks = [r["victim_rank_slowest"] for r in recs if r["victim_rank_slowest"] is not None]
    return {
        "tag": tag, "mode": "membership", "trials": n, "K": K,
        "top1_accuracy": round(acc, 3), "chance": round(1 / K, 3),
        "mean_victim_rank_slowest": round(statistics.mean(ranks), 2) if ranks else None,
        "victim_med_ms": round(statistics.median(
            [r["victim_ms"] for r in recs if r["victim_ms"]]), 1) if recs else None,
        "others_med_ms": round(statistics.median(
            [r["others_med_ms"] for r in recs if r["others_med_ms"]]), 1) if recs else None,
    }


def summarize(rows, tag):
    lab = [r["active"] for r in rows]
    sh = [r["shared_ms"] for r in rows]
    fr = [r["fresh_ms"] for r in rows]

    def med(xs, want):
        v = [x for x, l in zip(xs, lab) if l == want and x is not None]
        return round(statistics.median(v), 1) if v else None

    sh_ba, sh_th = best_bal_acc(lab, sh)
    fr_ba, _ = best_bal_acc(lab, fr)
    out = {
        "tag": tag, "mode": "activity", "rounds": len(rows),
        "n_active": sum(lab), "n_idle": sum(1 for l in lab if not l),
        # the exploit: can the co-resident attacker detect victim activity?
        "shared_auc": round(auc(lab, sh), 3),
        "shared_auc_ci95": auc_ci(lab, sh),
        "shared_bal_acc": round(sh_ba, 3) if sh_ba == sh_ba else None,
        "shared_threshold_ms": round(sh_th, 1) if sh_th else None,
        "shared_active_med_ms": med(sh, True),
        "shared_idle_med_ms": med(sh, False),
        # control 1: non-co-resident probe should be blind (AUC ~0.5)
        "fresh_auc": round(auc(lab, fr), 3),
        "fresh_auc_ci95": auc_ci(lab, fr),
        "fresh_bal_acc": round(fr_ba, 3) if fr_ba == fr_ba else None,
        "fresh_active_med_ms": med(fr, True),
        "fresh_idle_med_ms": med(fr, False),
    }
    # control 2: idle SHARED vs FRESH ~equal => no cache hit (salt honored)
    si, fi = out["shared_idle_med_ms"], out["fresh_idle_med_ms"]
    out["cache_hit_on_shared_idle"] = (bool(si is not None and fi is not None and si < 0.6 * fi))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:9203")
    ap.add_argument("--model", default="qwen")
    ap.add_argument("--mode", default="activity", choices=["activity", "membership", "covert"],
                    help="activity: detect victim active/idle; membership: recover which of "
                         "K candidate prompts the victim runs; covert: measure a sender->"
                         "receiver covert-channel bitrate (all under correct salt)")
    ap.add_argument("--rounds", type=int, default=60, help="rounds (activity) / trials (membership)")
    ap.add_argument("--candidates", type=int, default=10, help="K (membership mode)")
    ap.add_argument("--active-prob", type=float, default=0.5)
    ap.add_argument("--prefix-words", type=int, default=400, help="shared prefix P length")
    ap.add_argument("--victim-conc", type=int, default=8, help="victim concurrent gens")
    ap.add_argument("--victim-words", type=int, default=200, help="fresh suffix per victim req")
    ap.add_argument("--victim-max-tokens", type=int, default=128)
    ap.add_argument("--noise-conc", type=int, default=0,
                    help="background tenants generating ambient load on fresh prefixes")
    ap.add_argument("--no-victim-load", action="store_true",
                    help="membership control: victim only primes (no contention) -> chance")
    ap.add_argument("--ramp", type=float, default=0.8, help="let victim batch fill before probing")
    ap.add_argument("--drain", type=float, default=0.8)
    ap.add_argument("--probe-gap", type=float, default=0.05)
    ap.add_argument("--metrics", default="", help="comma engine /metrics urls (ground truth)")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--tag", default="activity")
    ap.add_argument("--out", default="")
    ap.add_argument("--attacker-salt", default="",
                    help="use this one salt for every probe (identity-bound tenant) "
                         "instead of a fresh salt per probe")
    ap.add_argument("--candidate-file", default="",
                    help="membership: JSON {'prompts': [...]} pool; each trial samples K real prompts")
    ap.add_argument("--header", action="append", default=[],
                    help="extra request header 'Name: value' (repeatable)")
    ap.add_argument("--complete", action="store_true",
                    help="read every stream to [DONE]: victims finish their generations and "
                         "probes time a full 1-token completion (default: first stream event)")
    a = ap.parse_args()
    global COMPLETE
    COMPLETE = a.complete
    for h in a.header:
        k, v = h.split(":", 1)
        HEADERS[k.strip()] = v.strip()
    if a.mode == "covert":
        summary = asyncio.run(run_covert(a))
        rows = []
    elif a.mode == "membership":
        recs = asyncio.run(run_membership(a))
        summary = summarize_membership(recs, a.candidates, a.tag)
        rows = recs
    else:
        rows, P = asyncio.run(run(a))
        summary = summarize(rows, a.tag)
    print("SUMMARY " + json.dumps(summary))
    if a.out:
        import os
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            json.dump({"args": vars(a), "summary": summary, "rows": rows}, f, indent=1)


if __name__ == "__main__":
    main()
