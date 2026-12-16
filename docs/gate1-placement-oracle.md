# Gate 1: Black-Box Placement Oracle (RQ1)

**Status:** ✅ Attack demonstrated (2–3 replicas); read channel survives background load — see [gate 3](gate3-load-sweep.md)
**Date:** 2026-11-12
**Data:** `results/a100_mig2_qwen1.5b/attack_replica_id_n2.jsonl`, `attack_blackbox_n2.jsonl`, `attack_replica_id_n3.jsonl`
**Code:** `routeleak/rq_attack.py`
**Testbed:** Chameleon A100-40GB, MIG (2× 3g.20gb and 3× 2g.10gb), Qwen2.5-1.5B, SGLang 0.5.19, stock sglang-router 0.3.2

## The question

Every prior result (RQ1–RQ5, the A100 reproduction) used **operator-side** ground truth: direct probes of each replica's cache. The proposal's decision gate 1 — "the single biggest risk" — asks whether an **API-only** attacker, who can only send prompts through the router and time its own tokens, can recover **which replica** a request ran on. Without that, the placement channel is only operator-observable.

This is that measurement.

## Attack: anchor interference

The attacker pins one long **anchor** prefix per replica (a fresh prefix sent through the cache-aware router sticks to one engine), then keeps every anchor decoding in a streamed generation and watches their **inter-token latency (ITL)**. When another request runs on a replica, it joins that engine's running batch, so the co-resident anchor's decode slows for the request's lifetime while anchors on other replicas keep streaming at their baseline. The attacker names the busy replica as the one whose anchor stalled.

MIG matters here in the attacker's favour: the slices don't contend with each other, so a stall on an anchor is unambiguous evidence that the target shares *that* engine — not background noise from a neighbour.

Per-probe signal (2 replicas, target on replica 1):

```
anchor0 ITL increase: 0.2 ms      anchor1 ITL increase: 7.7 ms   -> guess replica 1
```

The co-resident anchor slows ~8 ms per token; the other ~0.2 ms — a ~35× margin. The target is a full prefill under the attacker's own fresh salt, so it is a **0-KV-hit** request: the attacker learns placement without ever reusing the victim's cache.

## Results

Replica-identification accuracy, each cell pooled over 3 seeds × 100 one-shot trials (Wilson 95% CI):

| Replicas | Chance | **Black-box** (attacker only touches the router) | Direct (reference, see below) | Cache hits |
|---|---|---|---|---|
| 2 | 0.500 | **1.000** [0.989, 1.000] (360 trials) | 1.000 [0.987, 1.000] | 0 * |
| 3 | 0.333 | **0.967** [0.940, 0.982] (300 trials) | 1.000 [0.987, 1.000] | 0 |

\* 1 trial of 360 registered a cache hit; the rest were full-prefill 0-hit probes.

**The black-box oracle succeeds.** An attacker that only ever sends requests to the router identifies the replica a concurrent request is on with 97–100% accuracy, far above chance, with no cross-tenant cache hit.

## What "black-box" and "direct" mean here, precisely

The attack has two steps; we measured them so their roles are separable.

- **Read channel (the hard part):** does a co-resident request reveal its replica through an anchor's ITL? The **black-box** column answers yes: the attacker's anchors are pinned and streamed *through the router* (`--route-anchors`); the attacker never addresses a replica directly. This is the capability gate 1 is about.
- **Direct** column: the attacker's anchors are instead held on each replica directly. This is *not* a realistic attacker capability — it removes router routing from the measurement to isolate the pure interference physics. It is the upper bound and a control; it is 100% at both sizes.

Two honesty caveats on the setup, neither of which the attacker's decision rule depends on:

1. **Victim placement is controlled for labeling.** To get balanced ground truth, the victim's request is placed on a chosen replica (drawn at random each trial). The interference physics is identical however the victim reached that replica; in deployment it reaches it through the router, and [RQ2](rq2-composition.md) already shows that placement is prefix-determined and 100% co-located with a prior user of the same prefix. The oracle's input is only the anchors' timing — never the chosen label.
2. **Anchor→replica numbering uses an operator probe at setup.** The attacker's real capability is "tell which of my anchors the target co-resides with"; assigning that anchor a human-readable replica index is cosmetic and does not enter the attack.

## How this relates to the morning's residual signal

The [A100 reproduction](a100-reproduction.md) found a weak **passive** timing signal: a salted `cache_aware` probe is ~0.3 ms faster when it lands on the victim's replica (pooled AUC 0.627). That is the single-shot, no-anchor version of the same effect. This oracle is the **active** version: by pinning anchors and reading their decode under a controlled interfering load, the attacker turns that faint signal into near-certain replica identification. Same underlying cause (a request's placement is observable from co-resident timing); far stronger instrument.

## End-to-end consequence

Composing the two measured facts closes the loop the proposal's core claim needs:

- **RQ2:** with per-tenant salts and the stock router, the attacker's request is routed to the victim's replica (co-location 44/44–53/53) with **0** cache hits — the engine is fully isolated.
- **Gate 1 (here):** the attacker can *tell* which replica that is, black-box.

So an API-only tenant can confirm that another tenant recently used a candidate prefix — membership/recency — even though the engine never serves it a single byte of the victim's cache. That is the placement side channel surviving correct engine isolation, observed black-box.

## Limitations (what this is not yet)

- **Load: measured (gate 3).** This was the main remaining risk and it clears. The read channel survives background load — ≥93% up to moderate load and 73.3% under extreme load (24 concurrent background streams on 3 slices) vs 33% chance; the fully black-box *pinning* step is the load-sensitive part (65% at moderate load). See [gate3-load-sweep.md](gate3-load-sweep.md). The contention-collapse concern (arXiv 2609.06853, proposal §10) does not wash the signal out at these scales.
- **2–3 replicas.** MIG on one 40 GB A100 caps the replica count. Accuracy already slips 100% → 96.7% from 2 → 3 replicas in the black-box variant; larger fleets are untested.
- **Small model, short run.** Qwen2.5-1.5B; the ~8 ms co-resident stall is model- and slice-specific. Larger models and larger running batches may shrink the per-token margin (though they also lengthen prefill, which helps).
- **One-shot membership not yet run end-to-end.** Membership is established here by composition (RQ2 routing + this read). A dedicated end-to-end victim-present/absent run through the router, with the attacker making the decision from timing alone, is the clean capstone and is future work (`rq_attack.py --mode membership` is a stub).

## Defense

The [salt-aware router](defense-salt-aware-router.md) removes the oracle's premise rather than its signal: it keys routing on `(extra_key, cache_salt, prefix)`, so the attacker's request is no longer sent to the victim's replica (co-location → chance). With the attacker and victim no longer co-resident by construction, there is nothing for the anchors to detect. This is the same fix that drove co-location and the passive timing AUC to chance.

## Reproduce

```bash
# 2 replicas (chance 0.50)
scripts/mig.sh up           # 2x 3g.20gb
export MODEL=Qwen/Qwen2.5-1.5B-Instruct GPUS="$(scripts/mig.sh list)"
ROUTER_SO= scripts/launch.sh cache_aware 2
.venv/bin/python routeleak/rq_attack.py --mode replica_id --n-replicas 2 \
  --trials 100 --use-salt --route-anchors --seed 11 --out results/attack.jsonl

# 3 replicas (chance 0.33): 2g.10gb slices need CUDA graphs off
scripts/stop.sh all; scripts/mig.sh down
scripts/mig.sh up 2g.10gb 2g.10gb 2g.10gb
export GPUS="$(scripts/mig.sh list)" MEM_FRACTION=0.6 ENGINE_EXTRA_ARGS="--disable-cuda-graph"
ROUTER_SO= scripts/launch.sh cache_aware 3
.venv/bin/python routeleak/rq_attack.py --mode replica_id --n-replicas 3 \
  --trials 100 --use-salt --route-anchors --seed 11 --out results/attack.jsonl
```

---

## Next

1. ✅ **Load sweep** against the oracle — done, read channel survives ([gate3-load-sweep.md](gate3-load-sweep.md)).
2. **End-to-end membership** through the router, attacker-decided.
3. The other routers (Ray Serve, …): does the same oracle work where their index is salt-blind?
