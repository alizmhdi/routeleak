# RQ5: Defense — The Cost of Privacy-Preserving Routing

**Status:** ✅ Complete  
**Date:** 2026-09-25  
**Data:** `results/rq5_n4.jsonl`  
**SGLang version:** 0.5.19 (Docker: `lmsysorg/sglang:v0.5.19-cu129`), sglang-router 0.3.2

## Question

Can an operator defend against the placement side channel, and what does it cost?

## Approach

We quantify the efficiency cost of switching from `cache_aware` to `round_robin` routing by measuring cache hit rate, average TTFT, and tail latency under a realistic multi-tenant workload. We also test `random` as a middle-ground policy. The goal: establish whether the "price of privacy" is acceptable, and whether a better defense exists.

## Setup

- **Testbed:** sgpu9, 2× L40S GPUs, Docker containers
- **Model:** Qwen2.5-0.5B-Instruct, 4 replicas
- **Workload:** 10 tenants × 20 requests each = 200 total requests
- **System prompts:** ~500 words (~1500 tokens) per tenant, unique per tenant
- **Request schedule:** randomly interleaved across tenants (simulating concurrent multi-tenant traffic)
- **Caches flushed** before each policy run
- **Same seed** across all three policies for controlled comparison

## Results

| Policy | Cache hit rate | Avg TTFT | Median hit TTFT | Median miss TTFT | p95 TTFT |
|--------|---------------|----------|-----------------|-----------------|----------|
| `cache_aware` | **95.0%** | **11.5 ms** | 11.6 ms | 17.6 ms | **14.8 ms** |
| `random` | 80.0% | 12.1 ms | 11.5 ms | 17.3 ms | 17.4 ms |
| `round_robin` | 80.0% | 12.2 ms | 11.5 ms | 17.3 ms | 17.7 ms |

### Security vs efficiency summary (combining RQ1–RQ5)

| Policy | AUC (RQ1) | Fingerprint accuracy (RQ4) | Cache hit rate (RQ5) | Avg TTFT (RQ5) |
|--------|-----------|---------------------------|---------------------|----------------|
| `cache_aware` | 1.000 | 100% | 95% | 11.5 ms |
| `random` | 0.620 | — | 80% | 12.1 ms |
| `round_robin` | 0.467 | 24% (≈ random) | 80% | 12.2 ms |

## Interpretation

### The price of privacy is modest at small scale

Switching from `cache_aware` to `round_robin` costs:
- **15 percentage points** of cache hit rate (95% → 80%)
- **0.7 ms** average TTFT increase (11.5 → 12.2 ms, +6%)
- **2.9 ms** tail latency increase at p95 (14.8 → 17.7 ms, +20%)

In exchange, the operator eliminates:
- The TTFT timing side channel (AUC 1.0 → 0.47)
- Perfect system-prompt fingerprinting (100% → 24%)
- Persistent co-location (100% → 0%)

### Why round_robin still gets 80% cache hits

With 10 tenants and 4 replicas, round_robin distributes each tenant's 20 requests roughly evenly across all replicas (~5 per replica). After the first request from tenant T lands on replica R (cache miss), subsequent requests from T that also land on R (by rotation) hit the cache. With 20 requests across 4 replicas, each tenant gets ~4 cold misses (one per replica) and ~16 hits = 80%.

Under `cache_aware`, all 20 requests go to the same replica: 1 cold miss + 19 hits = 95%.

The gap comes from **cold-start misses** — each tenant must "warm up" every replica it touches under round_robin, vs just one replica under cache_aware.

### The cost grows with scale

The 15 pp gap understates the cost at production scale:

1. **More tenants, fewer repeat requests.** With 1000 tenants sending 2 requests each, cache_aware gives 50% hit rate (1/2 per tenant); round_robin gives ~12.5% (hit only if both requests land on the same replica, P = 1/N = 1/4, and only the second is a hit → 1/2 × 1/4 = 12.5%). The gap widens from 15 pp to 37.5 pp.

2. **Larger models, higher miss penalty.** Qwen2.5-0.5B has a ~6 ms miss penalty (17.6 − 11.6 ms). A Llama-3-70B would have 50–200 ms miss penalties per 1500-token prefix, making the TTFT cost of round_robin far more significant.

3. **Longer prefixes.** With 4700-token prefixes (as in RQ1), the miss penalty was 27 ms (44 − 17 ms). At 80% hit rate (round_robin) vs 95% (cache_aware), the average TTFT cost is (0.20 − 0.05) × 27 = 4.1 ms per request — modest per-request but significant at aggregate.

### Defense options ranked

| Defense | Eliminates timing leak | Eliminates placement leak | Cache efficiency | Deployable today |
|---------|----------------------|--------------------------|-----------------|-----------------|
| `round_robin` | ✅ | ✅ | Reduced (80% vs 95%) | ✅ |
| `--max-tree-size` tuning | Partially (after eviction) | Partially (after eviction) | Degraded | ✅ |
| TTFT noise injection | Partially | ❌ (RQ2: placement leaks independently) | Unchanged | ✅ (server-side) |
| **Salt-aware routing** | ✅ | ✅ | **Same as cache_aware** (measured: 95%) | Prototype ([patch](defense-salt-aware-router.md)) |

### The principled fix: salt-aware routing

The ideal defense is to make the router namespace its prefix index by `cache_salt`:

- Route on `hash(cache_salt + prefix)` instead of `hash(prefix)`
- Two tenants with different salts and the same prefix → different index entries → different replicas
- Same tenant (same salt, same prefix) → same index entry → same replica → cache hit

This would achieve:
- **Same-tenant efficiency** as `cache_aware` (95% in our setup)
- **Cross-tenant isolation** as `round_robin` (no co-location, no timing leak)
- **Zero efficiency cost** for the privacy guarantee

The implementation is minimal: the router's prefix tree key becomes `(salt, prefix_tokens)` instead of `prefix_tokens`. On `/v1/completions`, the SGLang router already receives `cache_salt` in the request body and ignores it (RQ2's source-code analysis). On chat and `/generate`, the router drops it entirely ([defense-salt-aware-router.md](defense-salt-aware-router.md)).

**Prior engineering work:** this is not a new mechanism. smg merged salt-aware cache-aware routing on 2026-09-06 ([smg#2435](https://github.com/smg-project/smg/pull/2435)), and llm-d reportedly seeds its prefix hashes with the salt. Both framed it as an efficiency fix. Our contribution is evaluating it as a security fix ([related-work.md](related-work.md)).

### Residual: public prefixes remain shared

Even with salt-aware routing, intentionally shared content (public system prompts, common few-shot templates) may be cached without salt for efficiency. As RQ4 showed, this creates a fingerprinting channel for application identity. The tension between cache efficiency for shared content and privacy for tenant identity is fundamental — it cannot be resolved by the router alone.

A complete defense requires:
1. **Salt-aware routing** for private/salted prefixes (eliminates the main leak)
2. **Policy decision** about public prefix sharing (accept the residual risk or salt everything and pay the cache cost)
3. **TTFT normalization** to mask any remaining timing signal from shared prefixes

## Limitations

1. **Small scale.** 10 tenants, 4 replicas, 200 requests. Production clusters have 100+ replicas and thousands of tenants. The relative cost of round_robin grows with scale (see analysis above).

2. **Small model.** Qwen2.5-0.5B has minimal miss penalty (~6 ms). Larger models would show a wider TTFT gap between policies.

3. ~~**No salt-aware router tested.**~~ Resolved: implemented and measured in [defense-salt-aware-router.md](defense-salt-aware-router.md) (95% hit rate, co-location at chance). That run also shows the TTFT differences between policies here (≤1 ms) are within run-to-run noise for a 0.5B model; hit rate is the reliable efficiency metric at this scale.

4. **Sequential requests.** Real multi-tenant traffic is concurrent. Under concurrency, cache contention and load imbalance effects may change the relative costs of different routing policies.
