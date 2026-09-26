# RQ2: Composition — Engine Isolation Does Not Compose with Router Placement

**Status:** ✅ Complete  
**Date:** 2026-09-25  
**Data:** `results/rq2_n4.jsonl`  
**SGLang version:** 0.5.19 (Docker: `lmsysorg/sglang:v0.5.19-cu129`), sglang-router 0.3.2

## Hypothesis

With per-tenant `cache_salt` enabled in the engine, the router's history-based index still reveals cross-tenant prefix sharing through placement — because the router builds its prefix index from prompt text alone and ignores the salt.

## Setup

- **Testbed:** sgpu9, 2× L40S GPUs, Docker containers
- **Model:** Qwen2.5-0.5B-Instruct, 4 replicas
- **Trials:** 100 per condition, randomized positive/negative, caches flushed between trials
- **Victim salt:** `"tenant_victim"`, Attacker salt: `"tenant_attacker"`

## Method

Each trial:
1. **Flush** all replica caches (trials are independent).
2. **Victim** sends prefix P with `cache_salt="tenant_victim"` through the router.
3. **Attacker** sends the same prefix (positive) or a different one (negative) with `cache_salt="tenant_attacker"`, records TTFT.
4. **Operator-side** (positive trials only): probe each replica directly with the victim's salt and the attacker's salt to find which replica holds each tenant's cache entry → measure **co-location** (same replica?).

Three conditions:
- **A.** `cache_aware`, no salt — RQ1 baseline
- **B.** `cache_aware`, with salt — engine isolates, router still co-locates?
- **C.** `round_robin`, with salt — no co-location, no timing signal

## Results

| Condition | AUC | Cache hit rate | Co-location rate | pos TTFT | neg TTFT |
|-----------|-----|---------------|-----------------|----------|----------|
| cache_aware, no salt | **1.000** | 100% | — * | 17.59 ms | 44.87 ms |
| cache_aware + salt | **0.477** (chance) | 0% | **100%** | 44.86 ms | 44.82 ms |
| round_robin + salt | **0.592** (chance) | 0% | **0%** | 44.82 ms | 44.91 ms |

\* Co-location measurement unreliable without salt: probing one replica with the shared prefix pollutes the cache for subsequent probes in the same namespace. AUC = 1.0 confirms co-location indirectly.

## Interpretation

**The salt kills the timing channel but not the placement channel:**

- **Condition A** (no salt): Same as RQ1 — AUC 1.0, the attacker reuses the victim's KV cache and gets a clean 17.6 ms vs 44.9 ms split.
- **Condition B** (salt): The engine correctly isolates — the attacker gets 0% cache hits and both positive and negative TTFT sit at ~44.8 ms (AUC ≈ chance). **But the router still sends the attacker's request to the same replica as the victim's** (co-location rate = 100%). The router's history-based index matches on prompt text and ignores `cache_salt`.
- **Condition C** (round_robin + salt): Neither timing nor placement leaks — co-location is 0%, as expected.

## Root cause: router explicitly ignores `cache_salt`

Source-code inspection of the latest sglang-router (main branch, Sep 2026) confirms this is by design:

```rust
// experimental/sgl-router/src/state/kv_events/wire.rs
// Keys the gateway does not route on (`cache_salt`, `session_id`) are ignored.
```

The router's event-based KV index skips `cache_salt` and `session_id` when building its prefix tree. This is true in every version of the router, including the latest.

## Additional finding: `cache_salt` was broken in SGLang ≤ 0.5.10

During investigation, we discovered that `cache_salt` was silently ignored by the **engine** in SGLang 0.5.9–0.5.10:

- The API accepted `cache_salt` and computed it into `extra_key` via `_compute_extra_key()`
- The tokenizer manager carried `extra_key` through correctly
- But `scheduler.py` **dropped it** when constructing the `Req` object (missing `extra_key=recv_req.extra_key` kwarg)
- Result: different salts shared the same KV cache — zero isolation

This was fixed in v0.5.11 (the kwarg was added). Our RQ2 experiment runs on 0.5.19 where salt works natively.

## What this means

Even with the engine defense working correctly, the router creates a second, unaudited copy of prefix-sharing information. The placement decision — which replica a request lands on — reveals that two tenants share a prefix, regardless of whether the engine's cache is isolated. This is a composition failure: engine isolation + salt-unaware router ≠ system-level isolation.

---

## Next Step → RQ3: Persistence

**Question:** Do router indexes and CPU/SSD KV tiers keep evidence of prefix sharing much longer than GPU memory does? Do tiered stores create distinguishable latency levels that reveal recency?

**Plan:**
1. Measure how long the router's prefix index retains routing decisions after the victim's cache is evicted from GPU memory.
2. If the testbed supports tiered KV caching (LMCache integration), measure latency tiers.
3. Compare decay curves: GPU cache vs router index vs tiered storage.

**Expected outcome:** The router's index persists indefinitely (it has no eviction), while GPU cache entries are evicted under memory pressure — so the placement leak outlives the timing leak.
