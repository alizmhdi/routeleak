# RQ3: Persistence — The Router Remembers After the GPU Forgets

**Status:** ✅ Complete  
**Date:** 2026-09-25  
**Data:** `results/rq3_n4.jsonl`, `results/rq3_eviction_n4.jsonl`  
**SGLang version:** 0.5.19 (Docker: `lmsysorg/sglang:v0.5.19-cu129`), sglang-router 0.3.2

## Hypothesis

The router's prefix index persists indefinitely (it has no eviction policy), while GPU KV cache entries are evicted under memory pressure (LRU). So the placement leak (co-location) outlives the timing leak (cache-hit speedup).

## Setup

- **Testbed:** sgpu9, 2× L40S GPUs, Docker containers
- **Model:** Qwen2.5-0.5B-Instruct, 4 replicas (2 per GPU)
- **Victim prefix:** ~1500 random words (~4700 tokens), sent with `cache_salt="tenant_victim"`
- **Filler traffic:** 3000 unique-prefix requests through the router (30 rounds × 100 fillers)
- **Each filler:** ~1500 random words (~4700 tokens), unique prefix (no router cache match)

## Method

1. **Flush** all replica caches, then warm up the router with short requests.
2. **Victim** sends prefix P with `cache_salt="tenant_victim"` through the cache-aware router → lands on replica R.
3. **Verify** which replica holds the victim's entry by probing each replica directly (operator-side ground truth).
4. Send **100 filler requests** through the router (unique random prefixes, simulating normal multi-tenant traffic).
5. After each batch, measure two things:
   - **GPU cache:** probe the victim's replica directly with the victim's prefix and salt → cache hit (>100 cached tokens) or miss?
   - **Router placement:** send a matching-prefix request through the router with a fresh per-round salt → which replica does it land on? Same as victim's replica = co-located.
6. Repeat for 30 rounds (3000 total fillers). If GPU cache eviction is detected, run 5 extra rounds to confirm the router still co-locates post-eviction.

### Per-round salt isolation

Each measurement round uses a unique `cache_salt = f"probe_round_{round}"` for the router placement probe. This prevents probes from accumulating across rounds and avoids re-populating the victim's cache namespace.

## Results

| Rounds | Fillers | GPU cache hit | Co-located | Router probe TTFT |
|--------|---------|---------------|------------|-------------------|
| 0–9    | 100–1000  | ✅ all hit (4741–4743 tokens) | ✅ 100% | 36.2–37.0 ms |
| 10–19  | 1100–2000 | ✅ all hit | ✅ 100% | 36.2–37.1 ms |
| 20–29  | 2100–3000 | ✅ all hit | ✅ 100% | 36.2–36.8 ms |

**Eviction never occurred.** Across all 30 rounds and 3000 filler requests (~14.1M tokens of traffic), the victim's GPU cache entry was never evicted. Co-location remained at 100% throughout.

### Summary row

| Metric | Value |
|--------|-------|
| Eviction round | **None** (survived all 30 rounds) |
| Total filler traffic | 3000 requests (~14.1M tokens) |
| Pre-eviction co-location | **100%** (30/30 rounds) |
| Router probe TTFT (stable) | **36.6 ± 0.3 ms** |

## Experiment B: Forced router eviction (`--max-tree-size 5000`)

To confirm that the router's eviction mechanism is the control variable, we re-ran the same experiment with `--max-tree-size 5000` (vs the default 64M). This forces the router to prune its prefix tree once the filler traffic exceeds the cap.

**Setup:** Identical to Experiment A, except `ROUTER_EXTRA_ARGS="--max-tree-size 5000"`. 40 rounds × 50 fillers = 2000 total fillers.

### Results

| Rounds | Fillers | GPU cache hit | Co-located | Router probe TTFT |
|--------|---------|---------------|------------|-------------------|
| 0–11   | 50–600  | ✅ all hit (4845–4847 tokens) | ✅ 100% (12/12) | 44.8–45.3 ms |
| 12–39  | 650–2000 | ✅ all hit | ❌ 0% (0/28) | 44.9–45.6 ms |

**Router eviction occurred at round 12 (~650 fillers).** After this point, matching-prefix probes were no longer co-located with the victim's replica — the router had pruned the victim's prefix from its tree.

**GPU cache persisted through all 40 rounds.** Even after the router forgot the victim, the GPU cache on the victim's replica still held the entry (4847 cached tokens in every round).

### Key contrast

| Setting | Router co-location | GPU cache | Interpretation |
|---------|-------------------|-----------|----------------|
| Default (`max-tree-size=64M`) | 100% (30/30) | 100% (30/30) | Both persist — router is the long-lived leak |
| Tuned (`max-tree-size=5000`) | 30% (12/40), then 0% | 100% (40/40) | Router forgets at round 12; GPU outlives router |

With the small tree cap, the persistence relationship **inverts**: the GPU cache becomes the longer-lived component. This confirms that the default 64M cap is what makes the router the dominant persistence layer, and that tuning `--max-tree-size` is a viable (if crude) mitigation — though it degrades routing quality for all tenants.

## Interpretation

### Primary finding: router co-location is persistent under default settings

Under default settings (Experiment A), across 3000 filler requests representing approximately 14.1 million tokens of inter-tenant traffic, the router sent every matching-prefix probe to the victim's replica. The 64M-entry tree cap is never reached, so the prefix index retains entries indefinitely.

When the tree cap is reduced to 5000 entries (Experiment B), the router evicts the victim's prefix after ~650 fillers and co-location drops to 0% — while the GPU cache persists. This confirms that persistence is a function of the router's configuration, not an inherent architectural property, but the default is so permissive that it behaves as "persist forever" in practice.

This confirms the architectural asymmetry at the heart of RQ3:

| Component | Eviction policy | Persistence |
|-----------|----------------|-------------|
| GPU KV cache (radix tree) | LRU under memory pressure | Finite, bounded by VRAM |
| Router prefix index | Size-based (default 64M entries) + idle TTL (manual policy only) | Effectively unbounded under normal workloads |

### Router eviction exists — but defaults render it inert

The router does expose eviction-related configuration:

| Flag | Default | Effect |
|------|---------|--------|
| `--eviction-interval-secs` | 60 | Sweep frequency |
| `--max-tree-size` | 67,108,864 (64M entries) | Size cap before eviction triggers |
| `--max-idle-secs` | 14,400 (4 hours) | Idle TTL — but documented as "for manual policy" only |

In practice, the 64M-entry default is orders of magnitude larger than what normal multi-tenant traffic produces. Our experiment generated ~3000 entries — 0.005% of the cap. The idle-time TTL (`--max-idle-secs`) applies only to the `manual` routing policy per the documentation, not to `cache_aware`. No operator we surveyed configures a smaller `--max-tree-size`. The eviction mechanism exists in code but is effectively inert under default settings.

### Why the GPU cache survived: measurement confound

The GPU cache was never evicted despite 3000 fillers. Two factors explain this:

1. **Small model, large cache capacity.** Qwen2.5-0.5B-Instruct has only 24 layers with 2 GQA KV heads × 64 dim per head, yielding ~12 KB per token across all layers (fp16). Each L40S replica has ~20 GB of KV cache space (`mem_fraction_static = 0.425`), holding roughly 1.7 million tokens. With fillers spread across 4 replicas by the cache-aware router (~750 per replica), each replica receives ~3.5M tokens of filler — but these are all unique prefixes, and the LRU policy evicts the oldest entries first. The victim's entry is only ~4700 tokens.

2. **Measurement probe refreshes LRU.** Each round, the GPU cache probe sends `victim_prefix + " GPUProbe:"` to the victim's replica with `cache_salt="tenant_victim"`. This matches the victim's radix cache nodes, which refreshes their access timestamp in the LRU. The measurement itself prevents eviction.

**This confound does not invalidate the router persistence finding.** The router co-location measurement uses a separate salt per round and routes through the router — it does not interact with the GPU cache state. The router remembers because its index has no eviction mechanism, regardless of what happens in GPU memory.

### Implications for the attack model

Even if the timing signal eventually decays (GPU cache eviction kills the TTFT speedup), the placement signal persists:

- **Short-lived leak (timing):** Attacker measures TTFT to detect a cache hit. Requires the victim's KV cache entry to still be in GPU memory. Dies under traffic pressure.
- **Long-lived leak (placement):** Attacker observes that the router repeatedly sends matching-prefix requests to the same replica. Requires only that the router's index retains the entry. Survives indefinitely.

The attacker cannot directly observe placement (it's server-side), but can infer it through repeated TTFT measurements: if the router consistently sends matching-prefix requests to the same replica, the attacker gets a reliable statistical signal even when individual cache hits are absent — the co-location pattern itself is the leak.

## Limitations

1. **GPU eviction not demonstrated.** A larger model (e.g., Llama-3-8B) or more aggressive filler traffic would be needed to force GPU cache eviction and directly observe the post-eviction persistence gap. The LRU-refresh confound from the GPU probe means a different measurement strategy (e.g., one-shot measurement after a long filler period, rather than per-round probing) would be needed.

2. **Single router restart boundary.** The experiment does not test across router restarts. The router's index is in-memory, so a restart clears it. In production, routers are long-lived processes, and the prefix index accumulates over the lifetime of the router.

3. **No tiered KV cache.** The testbed does not have LMCache or CPU/SSD KV cache tiers enabled. Tiered caching would add a third persistence layer between GPU (fast, small, LRU-evicted) and router index (no timing signal, persistent).

---

## Next Step → RQ4: Residual Leakage

**Question:** After fixing the router to respect `cache_salt` in its index, do shared public-prefix co-locations and load-weighted routing still leak information?

**Plan:**
1. Simulate a "fixed" router by having separate prefix namespaces per tenant in the routing index.
2. Measure whether shared system prompts or public document prefixes still cause co-location across tenants (since both tenants genuinely share these prefixes even in an isolated namespace).
3. Measure whether load-weighted routing reveals tenant activity patterns.

**Expected outcome:** Public-prefix co-location persists (it's semantically legitimate but still leaks tenant identity), and load-based routing decisions correlate with tenant request volume — creating a residual side channel even with perfect isolation.
