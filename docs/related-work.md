# Related Work and Positioning

**Last updated:** 2026-09-26 (upstream history + literature search)

This doc records what already exists — upstream engineering changes and academic work — so the paper claims only what is new.

## 1. Upstream engineering history

We found this while building the defense prototype. It changes what we can claim as new.

### Timeline

| Date | Where | Event |
|------|-------|-------|
| 2026-01-15 | PyPI | `sglang-router` 0.3.2 released. It pins `openai-protocol =1.0.0`. It is still the latest `sglang-router` on PyPI and the router bundled in every later SGLang release. |
| 2026-03-27 | [sglang#21571](https://github.com/sgl-project/sglang/pull/21571) | PR reports that the router "silently drops" engine-specific chat fields, `cache_salt` included, "before forwarding to backends". Framed as lost parameters. **Closed unmerged 2026-04-09.** |
| 2026-06-12 | crates.io | `openai-protocol` 1.8.0 adds a pass-through map to `ChatCompletionRequest` and `GenerateRequest`. `cache_salt` now reaches the engine for gateways built on ≥1.8.0. |
| 2026-09-04 | [smg#2420](https://github.com/smg-project/smg/issues/2420) | Issue: "cache_aware routing ignores cache_salt / extra_key, asserting prefix affinity the engine cannot serve". |
| 2026-09-05 | SGLang v0.5.19 | Ships router 0.3.2 (our testbed). |
| 2026-09-06 | [smg#2435](https://github.com/smg-project/smg/pull/2435) | **Merged:** "key cache-aware affinity under the request's cache partition". This is salt-aware routing. |
| 2026-09-18 | SGLang v0.5.20 | Still ships router 0.3.2 (`sgl-model-gateway/Cargo.toml` on `main` still pins `openai-protocol =1.0.0`). |
| 2026-09-20 | SGLang `main` | The experimental KV-event router (`experimental/sgl-router/src/state/kv_events/wire.rs`) still documents that "keys the gateway does not route on (`cache_salt`, `session_id`) are ignored". |
| 2026-09-24 | crates.io | `openai-protocol` 1.14.0 ships the `CachePartition` API. Its doc comment says "routing derives its cache namespace from this projection". |

smg (`smg-project/smg`, earlier `lightseekorg/smg`) is the successor to SGLang's `sgl-model-gateway` and publishes the `openai-protocol` crate.

### Status of each finding

**Salt dropped on chat and `/generate` (our finding): a bug.**
- Fixed upstream in `openai-protocol` 1.8.0 (June 2026).
- **Still present in every SGLang release through v0.5.20 and on `main`**, because SGLang's bundled router never moved past 0.3.2.
- The earlier report (sglang#21571) framed it as lost parameters. No upstream source we found notes that it silently disables tenant isolation.

**Salt-unaware routing (RQ2): a deliberate design choice, since reversed in smg.**
- It is deliberate in SGLang's own routers: the bundled 0.3.2 and the experimental KV-event router on `main`.
- smg reversed it on 2026-09-06 (#2435), with a design nearly identical to our patch (see §3).
- Upstream framed it as a routing-efficiency defect: the router pinned requests to workers "for a reuse that could not happen".
- The issue notes that the salt "is exactly what keeps tenant A's KV blocks from being served to tenant B". It does **not** identify placement itself as a cross-tenant channel, and it does not measure leakage.

**llm-d** (per smg#2420, not independently verified by us) already seeds its prefix-hash chain with the cache salt, in both its approximate and its precise (KV-event) prefix-aware paths. So llm-d's routing is salt-aware.

### Still unpartitioned in smg after #2435 (per the PR description)

- **KV-event mode:** "deliberately left unpartitioned".
- **gRPC paths:** the partition is set to `None`, because the typed gRPC/ZMQ wires do not yet carry the salt to the engine.
- **Unsalted requests:** unchanged by design, so shared public prefixes still co-locate (RQ4).
- **Load-based placement:** still depends on other tenants' traffic (RQ4's load channel).

## 2. Positioning: what is and is not novel

| Claim | Status |
|-------|--------|
| Salt-aware routing as a **mechanism** | **Not novel.** smg#2435 (merged 2026-09-06) and llm-d have it. Cite as concurrent/prior engineering work. |
| Router placement is a **cross-tenant side channel** (RQ1, RQ2) | **Novel; no paper found.** Upstream saw only an efficiency problem. EarlyBird's closest remark is about cache-aware *scheduling* inside one engine (§4.1). |
| Engine isolation does not compose with a salt-unaware router, **as a security failure** | **Novel for in-cluster routers**, with measurement: 100% co-location with the engine salt on. KeyPooling states the general principle for API relays (§4.3), so we must cite it and differentiate. |
| Salt drop on chat/`/generate` **disables tenant isolation** | **A new instance of a known class.** KeyPooling found API gateways that drop the cache-namespace field (e.g., "LiteLLM Chat dropped the field"). Ours is the first in a self-hosted serving router, and it is still in shipped SGLang. The bug itself was reported as lost parameters (sglang#21571). |
| Router state outlives GPU cache (RQ3) | **Novel; no paper found.** |
| System-prompt fingerprinting via routing (RQ4) | **Weak as a standalone contribution.** Identifying which candidate prompt is cached is a known capability (Gu et al., PROMPTPEEK). What's new is the multi-replica amplification (24% → 100%), so present RQ4 as an application of the RQ1 channel, not a new attack. Salt-aware routing doesn't address it, since public prefixes stay shared by design. |
| **Security evaluation** of salt-aware routing | Novel: co-location falls to chance with no hit-rate loss. Upstream did not evaluate the change as a security fix. |
| Residual exposure after the upstream fixes | Novel: KV-event and gRPC paths, unsalted traffic, and load channels remain open. |

### How the story changes

- **Before:** "We discovered a leak and propose a fix."
- **After:** "Cache-aware routing creates a cross-tenant channel. The ecosystem is patching parts of it for performance reasons, without recognizing the security side. We systematize the channel, measure it, show which fixes close it and what stays open, and report a live isolation bypass in shipped SGLang."

### Reviewer risk

A reviewer may say the problem is "already known and fixed". The paper has to say explicitly:
- The fix was motivated by efficiency and was never evaluated as a security fix.
- The fix is not in what SGLang ships.
- The fix leaves specific paths open.

## 3. Our patch compared with smg#2435

Both designs share the core idea:
- Hash the partition fields into a marker at the head of the routing key.
- Length-prefix each field before hashing.
- Treat empty strings as unset.
- Keep raw salts out of the tree and out of mesh gossip.
- Leave unpartitioned keys byte-identical to before.

smg#2435 also does three things ours does not:
1. It **excludes the marker from the match ratio**, so the marker alone can't push two unrelated prompts from one tenant over `cache_threshold`.
2. It **strips marker-like leading material from unpartitioned keys**, so an unsalted request cannot forge its way into a tenant's subtree. We considered this and relied on the salt digest being unguessable. smg's approach removes the reliance.
3. It covers smg's newer **token-tree and placement-index modes**, which don't exist in router 0.3.2. Both patches cover the imbalance fallback: ours does because the namespaced text is what the fallback inserts.

Our patch covers something smg's does not need to:
- It forwards `cache_salt` through SGLang's pinned `openai-protocol` 1.0.0 structs. smg got the equivalent fix from `openai-protocol` ≥1.8.0.

**For the paper:** evaluate smg#2435 directly, as a second salt-aware router alongside our patch. Use our patch as the minimal backport for the router SGLang actually ships.

## 4. Academic literature and practitioner work

**Search scope (2026-09-26):**
- About 20 web searches covering arXiv, NDSS/USENIX/ICML pages, GitHub, and vendor blogs.
- **Read in full text:** KeyPooling, EarlyBird, the Tinfoil post, and smg#2420/#2435.
- **Abstracts only:** everything else, so a routing discussion buried in a body could be missed.
- **Not searched:** ACM DL / IEEE Xplore full text.

**Re-run before submission.** Four relevant preprints appeared in Aug–Sep 2026 alone.

### 4.1 Prefix-cache timing attacks (engine-level, single instance)

| Work | Venue / date | Relevance |
|------|--------------|-----------|
| **EarlyBird**: "The Early Bird Catches the Leak" ([2409.20002](https://arxiv.org/abs/2409.20002)) | arXiv 2024 | TTFT-based prompt reconstruction on SGLang and commercial APIs. **Closest academic remark:** notes that cache-aware *schedulers* (SGLang, Parrot, Mooncake) make co-location "more efficient" for the attacker, but treats this only within one platform. Its threat model assumes both requests hit "the same platform". No routing across replicas. |
| **PROMPTPEEK**: "I Know What You Asked" | NDSS 2025 | KV-sharing prompt reconstruction on SGLang's radix cache (99–100% with template knowledge). Single instance. |
| **InputSnatch** ([2411.18191](https://arxiv.org/abs/2411.18191)) | 2024/2025 | Cache-sharing timing input theft. Single instance. |
| **Gu et al.**, "Auditing Prompt Caching in Language Model APIs" ([2502.07776](https://arxiv.org/abs/2502.07776)) | ICML 2025 | Found global cross-user cache sharing at 7 of 17 API providers. Black-box, provider level; no routing internals. |
| **OptiLeak** ([2602.20595](https://arxiv.org/abs/2602.20595)) | arXiv 2026 | RL-guided prompt reconstruction, fewer requests per token. |
| **SpliceLeak**: "Agent-Assisted Side-Channel Attacks on Non-Prefix KV Cache in RAG" ([2606.21842](https://arxiv.org/abs/2606.21842)) | arXiv Jun 2026 | Non-prefix KV fusion (vLLM + LMCache). Relevant to tiered/shared KV (RQ3), but a single deployment. |
| **Contention-induced reliability collapse** ([2609.06853](https://arxiv.org/abs/2609.06853)) | arXiv Sep 2026 | Attack AUROC drops under concurrent load (0.65 → 0.53) on vLLM, single server. **Relevant to us:** routing affinity may *restore* reliability that contention destroys. That's a possible experiment. |
| **Shadow in the Cache** ([2508.09442](https://arxiv.org/abs/2508.09442)) | NDSS 2026 | KV-cache inversion by an adversary with cache *access*. Different threat model. |

### 4.2 Engine-level defenses

| Work | Mechanism | Routing considered? |
|------|-----------|---------------------|
| vLLM `cache_salt` ([RFC #16016](https://github.com/vllm-project/vllm/issues/16016), [PR #17045](https://github.com/vllm-project/vllm/pull/17045)) | Salt seeds the first block hash | No |
| **SafeKV** ([2508.08438](https://arxiv.org/abs/2508.08438)) | Selective isolation of sensitive blocks | No |
| **PrefixWall / CacheSolidarity** ([2603.10726](https://arxiv.org/abs/2603.10726)) | Monitor cross-user reuse and isolate suspicious prefixes | No (abstract) |
| **CachePrune** ([2605.23640](https://arxiv.org/abs/2605.23640)) | Privacy-aware fine-grained KV sharing | Not checked beyond the title |
| **KVGov** ([2608.09225](https://arxiv.org/abs/2608.09225)) | HMAC per-principal salt plus audit | **No:** "operates strictly at the cache layer within individual inference nodes" |
| **PrefixShield** ([2608.01657](https://arxiv.org/abs/2608.01657)) | Cache admission against pollution | No (abstract) |

**Gap we fill:** every defense assumes the salt reaches the engine and ignores the router. Our RQ2 and salt-drop results show both assumptions fail in SGLang's shipped stack. These defenses are only as strong as the layer in front of them.

### 4.3 Gateways and relays (closest conceptual neighbors)

| Work | What it shows | Difference from us |
|------|---------------|--------------------|
| **KeyPooling** ([2608.17485](https://arxiv.org/abs/2608.17485)), Sun et al. | Aug 2026. Across five open-source API gateways (NewAPI, One API, uni-api, MetaAPI, LiteLLM, Sub2API), pooled upstream credentials collapse the providers' per-account cache isolation. Some adapters **drop the cache-namespace field** ("LiteLLM Chat dropped the field"). Principle: "a namespace derived from authenticated identity must survive every final cache lookup and write." | API relays in front of *hosted* providers (OpenAI, Anthropic). No self-hosted engines, no `cache_salt`, no replica placement (verified in full text). Our salt drop is the same class in a *serving-cluster router*. Our placement leak (RQ2) goes beyond their principle: it persists **even when the namespace survives to the engine**, because the router's own index is a second, un-namespaced copy. |
| **CacheProbe** ([2605.30613](https://arxiv.org/abs/2605.30613)) | SAGAI @ IEEE S&P 2026. Audits whether OpenRouter's shared credentials create global cache sharing. | Provider/relay level; no replica routing. |

**Positioning:** KeyPooling and CacheProbe make "intermediaries break cache isolation" an emerging theme, which helps our motivation. Our contribution is the **in-cluster** layer, where the intermediary is also the *placement* decision-maker.

### 4.4 Practitioner and engineering work on salt-aware routing

| Source | What | Framing |
|--------|------|---------|
| **Tinfoil**, "Architecting Secure Prompt Caching" ([blog](https://tinfoil.sh/blog/2026-07-14-secure-prompt-caching)), Verma & Servan-Schreiber, 2026-07-14 | Enclave router with routing key `hash(user_cache_secret, tinfoil_routing_secret, prefix)` and rendezvous hashing | **Security-motivated design, but no leak claim.** The routing secret prevents *DoS* through replica targeting. The post doesn't say that an un-namespaced router leaks through placement, and it measures nothing. **Cite as the closest prior design.** |
| **smg#2435** (§1) | Salt-aware cache-aware routing | Efficiency |
| **llm-d** precise-prefix routing ([docs](https://llm-d.ai/docs/well-lit-paths/foundations/precise-prefix-cache-routing)) | Block keys include the cache salt | Efficiency: "Salt isolation is enforced by the engine regardless; the above affects only routing accuracy for salted requests." That is exactly the assumption RQ2 refutes. |
| **LMCache PR #3892** | Per-`cache_salt` S3 bucket isolation | Tier-level tenant isolation, relevant to RQ3 |

### 4.5 Cache-aware routing systems (no security analysis)

These systems create the channel and, as far as we checked, only analyze efficiency: SGLang router, Preble, DLPM, llm-d, NVIDIA Dynamo, SkyWalker ([2505.24095](https://arxiv.org/abs/2505.24095)), DualMap ([2602.06502](https://arxiv.org/abs/2602.06502)), CacheRoute ([2608.19677](https://arxiv.org/abs/2608.19677)), Unified AI Gateway ([2609.06940](https://arxiv.org/abs/2609.06940)), and "An Internet for the KV Cache" ([2608.01526](https://arxiv.org/abs/2608.01526), a position paper with no security discussion).

### 4.6 Name collision to address in the paper

"LLM router" also means a **model router**, which picks which model answers a query. Examples: Rerouting LLM Routers (Shafran, Schuster, **Ristenpart**, Shmatikov; [2501.01818](https://arxiv.org/abs/2501.01818)) and RerouteGuard ([2601.21380](https://arxiv.org/abs/2601.21380)). This is a different system and threat, and the paper should say so early. Ristenpart co-authoring there makes the "Get Off My Cloud" framing both apt and worth handling carefully.

### 4.7 Bottom line

1. **Our core claim is unclaimed.** No paper we found treats cluster-level cache-aware *routing/placement* as a cross-tenant side channel, and none measures it. The closest are EarlyBird's one-line remark on engine-level scheduling and Tinfoil's design-only blog post.
2. **Composition failures are becoming a theme** (CacheProbe, May 2026; KeyPooling, Aug 2026). Our in-cluster version is new, and our placement leak survives even a correct namespace. Cite KeyPooling prominently and differentiate.
3. **Engine-level defenses (KVGov, PrefixWall, SafeKV) all ignore the router.** Our results show this leaves a gap, which is a strong motivation paragraph.
4. **RQ4 is weak as a standalone attack.** Present it as an application of the routing channel.
5. **Watch list before submission:** arXiv cs.CR for "routing" + "prefix cache"; KeyPooling follow-ups; smg and llm-d security docs; SGLang's response to disclosure.
