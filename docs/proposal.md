# ReplicaScope: Placement Side Channels in Salted LLM Serving

**Research proposal — CS699 / NDSS submission**
**Mahdi Alizadeh · October 2026**

> This proposal supersedes the original "Get On My Replica" proposal. It keeps that
> project's testbed and preliminary results but sharpens the central claim, in light of
> what we measured (RQ1–RQ5, [the salt-aware defense](defense-salt-aware-router.md)) and
> what the [literature and upstream audit](related-work.md) showed was already known.

## 1. Summary

Cache-aware LLM routers send each request to the replica most likely to already hold its
prefix in KV cache. This makes a request's **placement** depend on which prefixes previous
tenants sent. Engine-level defenses (`cache_salt`, KVGov, PrefixWall, SafeKV) stop one
tenant from *reusing* another tenant's KV blocks, but they say nothing about the router's
own prompt-dependent state: its affinity index, KV-event stream, and any external cache
tier.

**Core claim.** A tenant-isolated *engine* does not give a tenant-isolated *system*. Even
when per-tenant salting works perfectly and the attacker provably never gets a cross-tenant
cache hit, a remote attacker can still observe that a victim recently used a candidate
prefix, by detecting the victim-created routing affinity through placement.

The paper's thesis is that **tenant isolation in an LLM service is an end-to-end property
of the whole serving stack, not of the engine alone.** A request's prompt-dependent state
flows through many layers — gateway, router affinity index, engine KV cache, KV-event
stream, prefill/decode legs, and external cache tiers — and isolation holds only if the
tenant identity survives *every* hop and every stateful match respects it. We show where
that composition breaks today and how to repair it.

We will contribute (1) an **end-to-end isolation analysis** of the serving stack: a model
of every layer that holds prompt-dependent state, the composition property that must hold
across them, and a measurement of where real stacks violate it; (2) within that analysis,
a **black-box placement side channel** that survives correct engine salting — the sharpest
break, because it leaks with the engine provably isolated; (3) **ReplicaScope**, a
differential audit tool that traces one tenant's identity across all layers and reports
where it is dropped, collapsed, or ignored; and (4) a **principal-scoped routing identity**
defense that enforces one authenticated identity end-to-end, with a formal
*routing-noninterference* target. We already have a working defense prototype and
preliminary evidence for the composition failure; the open risk the project must retire is
whether the channel is observable **black-box**.

## 2. Why this framing (and not the obvious one)

Our earlier work and a literature/code audit established what is *not* novel, so the
proposal avoids claiming it:

- **Prefix-cache timing attacks** (PromptPeek/NDSS'25, EarlyBird, InputSnatch) and
  **engine defenses** (SafeKV, PrefixWall, KVGov) are prior art. They model a *single*
  shared cache, not a replicated service with a stateful router.
- **Salt-aware routing** already exists as an engineering fix (smg #2435; llm-d; Dynamo),
  framed purely as routing *efficiency* — "affinity the engine cannot serve." Nobody
  evaluates it as a security property, and nobody shows a leak that remains *after* it.
- **Cross-layer salt bugs** (llm-d #1389, SGLang #37160, and the chat/`/generate` salt drop
  we found) are real but are "lost-parameter" bugs. KeyPooling (arXiv 2608.17485) already
  made "intermediaries break cache isolation" a theme for hosted-API relays.

The one case no prior work covers: a placement channel observable by an **API-only tenant**
that **remains after engine isolation succeeds**. That is this proposal's contribution. The
salt bugs become *supporting evidence* that identity must compose across layers, not the
headline.

## 3. End-to-end stack model

The analysis treats the serving system as a pipeline of **stateful layers**, each of which
may hold or match on prompt-dependent state. A request carries a tenant identity (today,
at best, `cache_salt`). Isolation composes only if, at every layer, (a) the identity
**survives** the hop and (b) any state keyed on prompt content is also keyed on the
identity. One layer that fails either test reopens the channel for the whole system.

| # | Layer | Prompt-dependent state it holds | Must respect identity by | How we audit it |
|---|---|---|---|---|
| L0 | Client → gateway | — | authenticating the principal; deriving the identity | ReplicaScope config check |
| L1 | Gateway body forwarding | request body in flight | forwarding `cache_salt`/identity unchanged | salt-passthrough probe (built) |
| L2 | Router affinity index | prefix → replica history | keying the index on `(identity, prefix)` | co-location probe + black-box oracle |
| L3 | Engine KV cache | KV blocks | salting block hashes (the one layer prior work covers) | engine cache-hit counters |
| L4 | KV-event stream | block-hash → pod map the router consumes | hashing events under the identity | event-trace diff |
| L5 | Prefill/decode legs | per-leg routing + cache | identity on both legs | per-leg placement probe |
| L6 | External KV tier (LMCache/Mooncake) | offloaded blocks across instances | namespacing tier keys by identity | tier-key diff |

**What we already know per layer.** L1: shipped SGLang drops the salt on chat/`/generate`
(a survival failure). L2: SGLang/production-stack/AIBrix/Ray key the index on prompt text
only (a keying failure); smg/llm-d/Dynamo key on the salt. L3: salting works in current
engines. L4–L6: untested, and public reports (llm-d #1389, SGLang #37160) already show
tier/event layers handling `cache_salt` inconsistently. **The end-to-end claim is that no
deployed stack gets *all* layers right, so engine-only defenses are insufficient by
construction.** The placement channel (§7) is the sharpest consequence: it fires at L2 even
when L3 is perfect.

## 4. Threat model

- **Attacker:** an ordinary paying tenant. Can send prompts, choose lengths, issue
  concurrent requests, and time its own responses. **Cannot** see worker IDs, victim
  traffic, router logs, host/GPU metrics, or internal network traffic.
- **Victim:** another tenant whose prompts may contain a sensitive template, attribute, or
  workflow marker.
- **Operator:** honest, runs current software, assigns a **distinct unpredictable
  `cache_salt` per tenant**, and (in the core experiment) instruments the engine to confirm
  the attacker **never** receives a victim cache hit. Salt-propagation bugs are evaluated
  *separately* as composition failures; the main attack must not depend on them.
- **Target secret (phase 1):** candidate-prefix **membership and recency** — did the victim
  recently use prefix *p*? Full prompt reconstruction is explicitly out of scope for the
  core claim, because attacker probes can train a history-based router and pollute later
  measurements.

## 5. Preliminary results (already obtained)

These are measured on the sgpu9 testbed (2× L40S, Qwen2.5-0.5B, 4 replicas, SGLang 0.5.19,
sglang-router 0.3.2, Docker). They motivate the proposal and de-risk parts of it. **They
use operator-side ground truth, not the black-box oracle** — closing that gap is the
project's job.

| Finding | Evidence | Status for the new claim |
|---|---|---|
| Cache-aware routing restores the engine timing leak that round-robin dilutes | AUC **1.000** (cache_aware) vs 0.62 (random) vs 0.47 (round_robin) [RQ1](rq1-amplification.md) | Confirms placement carries the signal |
| **Placement leaks even with engine salt on** | salt on → timing AUC **0.477** (chance), 0 cache hits, but co-location **100%** (53/53, 95% CI [0.93,1.00]) [RQ2](rq2-composition.md) | **Directly supports the core claim** (operator-side) |
| Router affinity persists under heavy filler traffic | 100% co-location across 3000 fillers; router index has no effective eviction at defaults [RQ3](rq3-persistence.md) | Supports RQ3 (lifetime) — but see caveat 4 |
| Placement enables system-prompt fingerprinting | 100% vs 24% (K=5) [RQ4](rq4-fingerprint.md) | Becomes an *application* of the channel, not a separate attack |
| **Defense works and is ~free** | salt-aware router → co-location to chance (10/57 ≈ 18%, chance 25%), timing AUC 0.44, **cache hit rate unchanged 95%** vs stock cache_aware 95% [defense](defense-salt-aware-router.md) | Prototype of RQ4 defense already exists |
| Shipped SGLang drops `cache_salt` on chat/`/generate` | through-router chat AUC **1.0**, 100% attacker hits with salts set | Supporting evidence (composition bug), not the headline |

**Router audit (static, from source).** Confirms the composition problem is not SGLang-only:

| Router | Routing index keyed on tenant salt? |
|---|---|
| SGLang gateway 0.3.2 (shipped) | No |
| vLLM production-stack | No (prompt text only) |
| AIBrix (default prefix router) | No (tokens + model only) |
| Ray Serve prefix-aware router | No (prompt/messages text only) |
| smg (post #2435), llm-d, Dynamo KV-router | Yes |

This split is the measurement study's backbone: salt-blind routers are candidate leak
sites; salt-aware ones are reference designs and defense-cost baselines. **Per-router attack
results stay private until coordinated disclosure.**

## 6. Research questions

| RQ | Question | Measurement | Hypothesis |
|---|---|---|---|
| **RQ1 — Replica visibility** | Can an API-only attacker infer the selected replica from its own timing alone? | Anchor-interference oracle; blinded classification accuracy & MI vs 1/N | Controlled anchor interference identifies the replica above 1/N under moderate load |
| **RQ2 — Cross-tenant leakage** | With distinct salts and zero cross-tenant KV hits, can the attacker tell a victim recently used prefix *p*? | Victim-present vs victim-absent, randomized one-shot trials | Victim-created affinity is observable black-box without any KV hit |
| **RQ3 — End-to-end generality & lifetime** | Across the full stack (L2 router index, L4 KV-event stream, L6 external tier), which layers leak, and for how long? | History- vs event-based routers; KV-event and LMCache tiers; TTL sweeps | At least one layer per deployed stack fails; leakage tracks each layer's state lifetime and can outlive GPU-resident KV |
| **RQ4 — End-to-end defense** | Does one authenticated identity enforced at every layer (L1–L6) close the channel at acceptable cost? | Principal-scoped routing identity; AUC + cache-locality cost | Isolation-consistent identity across all layers drives AUC to chance with modest locality loss |

## 7. Attack design

**Replica fingerprinting (RQ1).** The attacker creates several unrelated anchor prefixes
and makes each sticky to a replica via cache-aware routing. Pairwise interference tests
find anchors on distinct replicas. To test which replica a probe landed on, the attacker
runs a controlled long request on anchor *Aᵢ* and reads either the probe's TTFT or *Aᵢ*'s
inter-token latency. Added load is kept **below the router's imbalance threshold** so
affinity, not load-balancing, controls placement.

**Prefix-membership test (RQ2).** Victim sends candidate *p* with private salt *sᵥ*. A
salt-blind router records *p → R*; the engine stores only the *(sᵥ, p)* key. The attacker
later sends *p* with a different salt *sₐ*. The engine does a full prefill (confirmed miss),
but a salt-blind router still sends the request to *R*. The placement oracle reveals this
victim-created affinity. In the victim-absent control, the same request follows cold-start
placement. One-shot randomized trials with fresh router state prevent the attacker's own
probe from becoming the signal.

## 8. Defense: principal-scoped routing identity

A trusted gateway derives one opaque identity from `(authenticated principal, model
version, adapter, sharing policy)` and injects it into **every** prompt-dependent key:
router history, engine cache, KV-event hashes, and external store keys. Clients cannot
forge another tenant's identity; cross-tenant sharing only via an explicit operator
sharing-group.

- **Invariant:** a private request may update state only in its own namespace; the router
  must never treat two requests as equivalent when the engine/policy treats them as
  distinct.
- **Security target — routing noninterference:** for two executions differing only in a
  victim's private prefix, the distribution of attacker-visible placements and timings is
  indistinguishable after conditioning on public aggregate load. Exact namespace separation
  is the primary guarantee; randomized routing is secondary (repeated probes average out
  noise).
- **Prototype in hand:** our [salt-aware SGLang router patch](defense-salt-aware-router.md)
  already keys the affinity index on `(extra_key, cache_salt, prefix)` and, in the
  operator-side eval, drops co-location to chance while preserving the 95% cache hit rate.
  The project generalizes this from `cache_salt` to a gateway-derived identity and across
  routers.

**ReplicaScope (audit tool) — the end-to-end analysis, operationalized.** ReplicaScope runs
differential tests between two principals at **every layer of the §3 stack model** (L1
body forwarding, L2 router index, L3 engine cache, L4 KV-event stream, L5 PD legs, L6
external tier) and reports, per layer, whether the identity survived and whether stateful
matching respected it. Output: mismatched identities, dropped-salt hops, unexpected
cross-principal affinity, stale router entries, and measured channel capacity. Each of our
built probes (salt passthrough, co-location, cache-hit counters) is one layer's check;
ReplicaScope is their composition into a single pass over the stack. It is useful even for
systems that already salt correctly, which makes the audit a contribution independent of
whether the black-box attack succeeds.

## 9. Experimental plan

- **Testbed:** 2× physical L40S, **one replica per GPU** for the causal core experiment (so
  router leakage is not confused with intra-GPU process interference). Scale to 4–8 logical
  replicas only after the two-replica result is stable; report oversubscribed-GPU runs
  separately.
- **Routers:** SGLang gateway, llm-d, Dynamo (Ray Serve if time permits).
- **Engines:** vLLM and SGLang, APC on, per-tenant salts on.
- **Models:** **Llama-3.2-1B as the primary** (Qwen2.5-0.5B/1.5B only for cheap smoke
  tests) — see caveat 2.
- **Tiers:** GPU memory first; LMCache DRAM/NVMe only after the GPU-level channel is
  established.
- **Controls:** victim present/absent (randomized order); distinct salts + cache-hit
  counters; router policy ∈ {round-robin, salt-blind affinity, salt-aware affinity};
  load ∈ {idle, replay, high}; fresh/one-shot router state per trial.
- **Metrics.** Security: replica-classification accuracy, AUC, FPR, MI (bits/probe),
  leakage half-life. Correctness: **zero** cross-tenant KV hits in the salted core, identical
  outputs across conditions. Cost: p50/p99 TTFT, inter-token latency, throughput, hit rate,
  router overhead. Stats: blinded randomized trials, bootstrap CIs, pre-registered
  classifier/threshold, pilot-based power analysis.

## 10. Decision gates (ordered by risk)

1. **Black-box oracle unproven — the single biggest risk.** All current evidence uses the
   operator-side co-location probe; we have **no** data yet that anchor interference alone
   recovers the replica. **Gate (weeks 1–3):** two-replica anchor oracle must beat the 1/N
   baseline under moderate load. If AUC stays near chance, drop the NDSS attack claim and
   fall back to the defense+audit paper.
2. **Small-model timing noise.** In our defense eval, inter-policy TTFT gaps (≤1 ms on
   0.5B) were within run-to-run noise. The attack reads *queue interference*, a finer signal
   than hit/miss. Mitigation: run the core experiment on Llama-3.2-1B or larger from the
   start; budget for a bigger model if 1B is too quiet.
3. **Contention collapse (Abu Bakar, arXiv 2609.06853).** Timing-attack AUROC collapses
   under load (0.65→0.53). Our premise is a timing-derived signal *under* background traffic,
   so this is the most likely cause of a gate-1 failure. Confront it early as an explicit
   load sweep.
4. **RQ3 persistence confound.** Our RQ3 never achieved GPU eviction (the measurement probe
   refreshed the LRU). The lifetime claim needs a one-shot post-filler measurement, not
   per-round probing.
5. **Probe self-contamination.** One-shot randomized trials for the core result; repeated
   extraction is a separate extension needing a non-polluting probe.

## 11. Novelty boundaries

We will **not** claim that salting, salt-propagation bugs, or prefix-cache timing attacks
are new. The new claim is the **observable placement channel that remains after engine
isolation succeeds**, plus the cross-layer identity formulation and audit. We distinguish
**placement membership/recency** (revealing use of a medical/legal/financial/agent template)
from **full prompt extraction** (a strengthening, not required). We will also disambiguate
"LLM router" (replica placement) from model-selection routers (Rerouting LLM Routers,
COLM'25), a different system and threat.

## 12. Schedule (14 weeks)

| Weeks | Milestone |
|---|---|
| 1–2 | Two isolated replicas; reproduce router affinity with salts on (Llama-1B) |
| 3–4 | Anchor-based placement oracle; **phase-one decision gate** |
| 5–6 | One-shot candidate-prefix membership; measure self-contamination |
| 7–8 | Evaluate SGLang gateway, llm-d, Dynamo under realistic background traffic |
| 9–10 | Implement ReplicaScope across all stack layers (L1–L6: body, router index, engine, KV-event stream, PD legs, LMCache tier); disclose any newly found isolation mismatches |
| 11–12 | Principal-scoped routing identity; security/performance tradeoff |
| 13–14 | Statistics, artifact packaging, paper draft |

## 13. Ethics and disclosure

All attacks run on a private testbed with synthetic victim prompts — no commercial APIs, no
shared clusters, no real private data. Any new vulnerability is disclosed privately to
maintainers before publication (SGLang first, since it is already measured). The artifact
defaults to local test mode and ships no third-party scanning automation.

## 14. Key references

PromptPeek (NDSS'25) · EarlyBird (2409.20002) · InputSnatch (2411.18191) · SafeKV
(2508.08438) · PrefixWall (2603.10726) · KVGov (2608.09225) · KeyPooling (2608.17485) ·
Rerouting LLM Routers (COLM'25) · CacheRoute (2608.19677) · Contention collapse
(2609.06853) · "Cache Me, Catch You" (NDSS'26) · Ristenpart et al., "Hey, You, Get Off of My
Cloud" (CCS'09) · llm-d #1389 · SGLang #37160 · smg #2435. Full annotations in
[related-work.md](related-work.md).
