# RQ1: Amplification — Cache-Aware Routing Restores the Timing Side Channel

**Status:** ✅ Complete  
**Date:** 2026-09-25  
**Data:** `results/rq1_n4.jsonl`

## Hypothesis

Engine-level prefix-cache timing leakage is diluted under round-robin routing (probe reaches victim's replica only 1/N of the time) and fully restored under cache-aware routing (probe is sent there every time).

## Setup

- **Testbed:** sgpu9, 2× L40S GPUs
- **Model:** Qwen2.5-0.5B-Instruct, 4 replicas (2 per GPU)
- **Router:** sglang-router 0.3.2 (SGLang 0.5.9)
- **Trials:** 200 per policy, randomized positive/negative per trial
- **Seeds:** distinct per policy, caches flushed between policies
- **Prefix length:** ~1500 random words (~4700 tokens)

## Method

Each trial:
1. **Victim** sends a fresh random document as a prompt prefix.
2. **Attacker** sends either the same prefix (**positive** — correct guess) or a different random prefix of equal length (**negative** — wrong guess), with 50/50 probability.
3. Attacker records their own **time-to-first-token (TTFT)**.
4. Metric: **AUC** = P(negative TTFT > positive TTFT). AUC = 0.5 means no signal; AUC = 1.0 means the attacker can perfectly distinguish correct from incorrect guesses using latency alone.

## Results

| Policy        | Attacker AUC | Positive cache hits | pos median TTFT | neg median TTFT |
|---------------|-------------|---------------------|-----------------|-----------------|
| `round_robin` | **0.516**   | 0 / 101             | 44.0 ms         | 44.1 ms         |
| `random`      | **0.630**   | 19 / 94 (≈ 1/N)    | 43.8 ms         | 44.0 ms         |
| `cache_aware` | **1.000**   | 92 / 92             | 17.8 ms         | 44.0 ms         |

### Reproduced on SGLang 0.5.19 (Docker)

| Policy        | Attacker AUC | Positive cache hits | pos median TTFT | neg median TTFT |
|---------------|-------------|---------------------|-----------------|-----------------|
| `round_robin` | **0.467**   | 0%                  | 44.65 ms        | 44.62 ms        |
| `random`      | **0.620**   | 33.6% (≈ 1/N)      | 44.28 ms        | 44.40 ms        |
| `cache_aware` | **1.000**   | 100%                | 17.46 ms        | 44.63 ms        |

Results are consistent across both versions — the amplification effect is version-independent.

## Interpretation

- **Round-robin** dilutes the signal completely. The attacker's probe rotates away from the victim's replica, so both positive and negative probes see full prefill (~44 ms). AUC is at chance.
- **Random** gives the 1-in-N baseline. ~25% of positive probes land on the victim's replica, pulling AUC to 0.63 — measurable but weak.
- **Cache-aware** restores the leak perfectly. Every positive probe is co-located with the victim's cached prefix, yielding a clean 17.8 ms vs 44.0 ms split and AUC 1.0.
- Negative TTFT is identical (~44 ms) across all three policies — only the positive TTFT changes. This confirms the leak is **placement** (where the router sends the request), not an artifact.

## Bugs fixed before this clean run

1. **Stale router:** Router renames its process to `sglang::router`; `pkill` missed it. A stale round-robin router served all earlier runs. Fixed `stop.sh` to kill by listening port.
2. **Seed reuse:** All policies reused seed 0, so "fresh" documents were already cached. Fixed with per-policy distinct seeds.
3. **Strict alternation:** Deterministic pos/neg ordering let round-robin split them onto fixed replicas. Fixed with randomized per-trial coin flip.

---

## Next Step → RQ2: Composition

**Question:** With per-tenant `cache_salt` enabled in the engine, does the router's history-based index still reveal cross-tenant prefix sharing through placement?

**Plan:**
1. Enable `cache_salt` on the SGLang replicas (per-tenant cache isolation at the engine level).
2. Send the same prefix from two "tenants" (different salt values) and measure whether the router still routes the second request to the same replica as the first.
3. Compare with and without `cache_salt` in both the engine and the router.
4. This doubles as the first check in the planned RouteLeak audit tool.

**Expected outcome:** The history-based router index ignores `cache_salt`, so it still co-locates the requests even though the engine's caches are isolated — isolation doesn't compose.
