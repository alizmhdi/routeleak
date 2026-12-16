# RQ4: Residual Leakage — System-Prompt Fingerprinting via Cache-Aware Routing

**Status:** ✅ Complete  
**Date:** 2026-09-25  
**Data:** `results/rq4_n4.jsonl`  
**SGLang version:** 0.5.19 (Docker: `lmsysorg/sglang:v0.5.19-cu129`), sglang-router 0.3.2

## Hypothesis

Even if the router were fixed to namespace private content by `cache_salt`, shared public prefixes (system prompts, few-shot templates) remain unsalted for cache efficiency. Cache-aware routing co-locates requests sharing these public prefixes, enabling an attacker to fingerprint which application (system prompt) the victim is using.

## Attack Scenario

A shared LLM platform hosts K applications, each with a distinct system prompt. The prompts are public (known to all tenants) and cached without per-tenant salt for efficiency. The attacker does not know the victim's private input — only that the victim is using one of the K applications. The attacker probes with each candidate system prompt and uses TTFT to identify which one the victim chose.

## Setup

- **Testbed:** sgpu9, 2× L40S GPUs, Docker containers
- **Model:** Qwen2.5-0.5B-Instruct, 4 replicas
- **K = 5** candidate system prompts (~500 random words each, ~1500 tokens)
- **Trials:** 100 per policy, caches flushed between trials
- **Probe order:** randomized per trial to avoid ordering bias

## Method

Each trial:
1. **Flush** all replica caches.
2. **Victim** picks system prompt S_i (uniform random from K candidates), appends private user content, sends through the router (no salt — public prefix).
3. **Attacker** sends K probes through the router, one with each candidate system prompt (randomized order). Records TTFT for each.
4. **Attacker's guess:** argmin(TTFT) — the probe with the lowest latency is the one that matched the victim's system prompt (co-located + cache hit).
5. Record whether the guess is correct.

Two conditions:
- **cache_aware** — router co-locates matching prefixes → cache hit → TTFT drop
- **round_robin** — baseline, no co-location → no signal

## Results

| Policy | Identification accuracy | Random baseline (1/K) | Median matching TTFT | Median non-matching TTFT |
|--------|------------------------|-----------------------|---------------------|-------------------------|
| `cache_aware` | **100%** (100/100) | 20% | **11.4 ms** | 14.7 ms |
| `round_robin` | **24%** (≈ random) | 20% | 17.0 ms | 14.9 ms |

### Per-batch accuracy (cache_aware)

| Trials | Cumulative accuracy |
|--------|-------------------|
| 10     | 100% |
| 20     | 100% |
| 50     | 100% |
| 100    | 100% |

Every single trial was correctly identified. The attack never failed across 100 trials.

## Interpretation

### Cache-aware routing enables perfect system-prompt fingerprinting

Under cache-aware routing, the attacker correctly identifies the victim's system prompt in **100% of trials**, up from the 20% random baseline. The mechanism is the same as RQ1 — co-location + cache hit — but applied to a concrete attack scenario.

The TTFT gap is smaller than RQ1 (~3 ms vs ~27 ms) because the system prompts are shorter (~1500 tokens vs ~4700 tokens). A 3 ms gap is still perfectly distinguishable — the attack never produced a false identification across 100 trials.

### Round-robin eliminates the signal

Under round_robin, accuracy drops to 24% (≈ chance). No probe gets a reliable cache hit because the victim and attacker probes are distributed across different replicas. TTFT is noise-dominated and the matching probe is no more likely to be the fastest.

### Why this matters as a "residual" leak

This attack persists even in a hypothetical deployment with a "fixed" router that respects `cache_salt` for private content:

1. **System prompts are public.** They are published by each application and known to all users. Salting them would defeat shared caching, increasing costs and latency.
2. **The router legitimately caches them.** Even a salt-aware router would share cache entries for public prefixes across tenants — that's the whole point of prefix caching.
3. **The attacker learns which application the victim uses.** This reveals the victim's intent (coding, medical, legal, creative writing, etc.) without accessing their private input.

The fundamental tension is:
- **Cache efficiency** requires sharing prefix cache entries for public content
- **Privacy** requires preventing cross-tenant information flow through shared entries
- These goals conflict when the cache-aware router's placement decisions are observable through TTFT

### Practical attack surface

In a real deployment:
- The attacker needs to know the set of candidate system prompts (public knowledge)
- One probe per candidate per trial (~5 requests for K=5)
- No special access required — standard API calls
- Works even with very short prefixes (~1500 tokens, 3 ms gap)
- Scales to larger K with modest probe cost

## Limitations

1. **Synthetic system prompts.** We used random word documents, not real system prompts. Real system prompts vary more in length and may share common prefixes (e.g., "You are a helpful assistant..."), which could create false matches.

2. **No salt on system prompts.** We tested without `cache_salt` on any part of the request. A real deployment might salt user content while leaving system prompts unsalted, or use a shared salt for public prefixes. The attack surface depends on which prefix segments are salted.

3. **Load inference not tested.** RQ4 originally proposed testing load-weighted routing as a second residual channel. We focused on the system-prompt fingerprinting attack, which is more directly actionable. Load inference remains a potential additional channel.

---

## Next Step → RQ5: Defense

**Question:** Can a router respect the same cache isolation as the engine — routing with `cache_salt`-aware prefix matching — at modest cost?

**Plan:**
1. Measure the cost of salt-aware routing: modify the routing decision to namespace prefix matches by `cache_salt`, then measure routing accuracy (cache hit rate) and latency overhead.
2. Test whether per-tenant prefix namespacing in the router eliminates the co-location leak from RQ2 and the fingerprinting attack from RQ4.
3. Evaluate the trade-off: does salt-aware routing reduce cache efficiency enough to matter?

**Expected outcome:** Salt-aware routing eliminates the private-prefix co-location leak and blocks fingerprinting of salted prefixes, but public (unsalted) prefixes remain shared — creating a principled boundary between shared efficiency and tenant isolation.
