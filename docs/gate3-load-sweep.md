# Gate 3: Load Sweep — Does the Placement Oracle Survive a Busy Server?

**Status:** ✅ Read channel survives load; fully black-box path degrades gracefully
**Date:** 2026-11-12
**Data:** `results/a100_mig2_qwen1.5b/loadsweep_n3.jsonl`, `loadsweep_run.log`
**Code:** `routeleak/rq_attack.py` (oracle), `routeleak/bg_load.py` (background load), `scripts/run_loadsweep.sh`
**Testbed:** Chameleon A100-40GB, 3× 2g.10gb MIG slices, Qwen2.5-1.5B, SGLang 0.5.19, stock sglang-router 0.3.2

## The question

The [gate-1 oracle](gate1-placement-oracle.md) was measured on an **idle** system. Its signal is a queue/batch-interference effect, and the contention-collapse literature (arXiv 2609.06853, proposal §10) warns that exactly this kind of signal can wash out when the engines are already busy. That made the load sweep the **single biggest remaining risk** to the attack. This is that measurement.

## Method

The oracle is unchanged. We add `bg_load.py`: it holds `per_replica` completion requests in flight on **every** replica at once (sent directly to each engine, round-robin, so all three carry the same load), each a fresh random prefix under a unique salt — unrelated tenants continuously decoding on the same engines. We sweep `per_replica ∈ {0,1,2,4,8}` (so up to 24 concurrent background streams across the 3 slices) and run the replica-id oracle at each level: 60 one-shot trials, n=3 replicas (chance 0.333), per-tenant salts on, caches flushed before each level.

Two attacker configurations:

- **Read channel** (direct-held anchors): isolates the question *"can a co-resident request still be read through an anchor's inter-token latency when the engine is busy?"* — the core primitive.
- **Fully black-box** (`--route-anchors`): also pins the anchors *through* the cache-aware router, so the whole attack, pinning included, is API-only. Tested idle and at moderate load as a stretch.

## Results

Replica-id accuracy, 60 trials per cell, n=3, chance **0.333**, 0 cross-tenant cache hits at every level.

| Background load (per replica) | Concurrent bg streams | **Read channel** | Fully black-box |
|---|---|---|---|
| 0 (idle) | 0 | **1.000** | 0.983 |
| 1 | 3 | **0.933** | — |
| 2 | 6 | **0.933** | 0.650 |
| 4 | 12 | **0.950** | — |
| 8 | 24 | **0.733** | — |

(The 0.933 → 0.950 wiggle at 1–4 is within the ±~6-point Wilson band of a 60-trial estimate; the honest reading is "flat near 0.93–0.95 up to moderate load.")

## Interpretation

**The read channel is robust.** Co-resident interference still identifies the replica at **≥93%** with every engine running up to 4 competing streams, and even under extreme load (24 concurrent background decodes on three 10 GB slices) it holds **73.3%** — more than 2× chance. The per-token stall from the target (≈10–14 ms on the co-resident anchor) stays large relative to the noise background traffic adds (which lifts the *other* anchors' deltas only to ≈1–2 ms). The idle-system result was not an artifact of an idle system.

**Where load does bite** is the setup step of the *fully* black-box path. Pinning anchors through the cache-aware router (`--route-anchors`) depends on the router's placement being stable; under load the router's choices jitter, anchors are less cleanly one-per-replica, and accuracy falls to 0.65 at moderate load (still ~2× chance). This is a limitation of *pinning under load*, not of the read — and an attacker controls when to pin (it can pin during a quiet window, then read whenever it likes).

**The misses are mostly a weak-estimator artifact, so these numbers are a floor.** Inspecting the per-trial deltas, most errors under load are single anomalous *negative* ITL deltas on the target's own anchor — a background request landing in the anchor's "before" window makes its baseline look slow, so `during − before` goes negative and the argmax picks another anchor (e.g. trial 44 at load 1: deltas `[-28.99, 0.2, 1.0]`, true 0, missed). The sweep used the simplest estimator: one probe, mean ITL (`--repeats 1`). A median-ITL statistic or a few repeats with a majority vote would reject these outliers and recover most of the lost accuracy. We report the single-probe floor rather than tune it.

## Consequence for the project

Gate 3 was the main open scientific risk to the gate-1 result, and it clears: **the placement side channel is not an idle-system curiosity** — its core read survives realistic engine contention. Combined with [RQ2](rq2-composition.md) (the router co-locates tenants the engine isolates) and [gate 1](gate1-placement-oracle.md) (the co-location is readable black-box), the attack stands under load.

## Limitations

- **Single-probe, mean-ITL estimator.** Deliberately un-tuned; the floor, not the ceiling (see above).
- **3 replicas, 2g.10gb slices, Qwen2.5-1.5B.** The absolute stall and the load at which it degrades are hardware- and model-specific; the degradation point will move with engine size and running-batch size.
- **Background load is synthetic and uniform** (equal concurrency per engine, direct to replicas). A skewed or bursty real workload could help or hurt; not swept here.
- **Fully black-box pinning under load** is the weak link and is only sampled at one load level.

## Reproduce

```bash
# 3× 2g.10gb slices, 3 cache_aware replicas + router already up
export MODEL=Qwen/Qwen2.5-1.5B-Instruct
bash scripts/run_loadsweep.sh          # writes results/loadsweep_n3.jsonl + loadsweep_run.log
```

## Next

1. Re-run the degraded cells with `--repeats 3` (majority vote) and a median-ITL statistic to show the floor-vs-tuned gap.
2. Sweep the fully black-box path across all load levels, and try pin-once-then-read to separate pinning fragility from read fragility.
