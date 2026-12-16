# Defense: Salt-Aware Cache-Aware Routing

**Status:** ✅ Prototype implemented and evaluated  
**Date:** 2026-09-26  
**Data:** `results/defense_leak_n4.jsonl`, `results/defense_eff_n4.jsonl`  
**Base:** SGLang v0.5.19 `sgl-model-gateway` (= sglang-router 0.3.2), Docker `lmsysorg/sglang:v0.5.19-cu129`  
**Patch:** `router-patch/sgl-model-gateway.patch`, `router-patch/openai-protocol.patch`

## Summary

RQ5 argued that the router should key its prefix index on the same namespace as the engine. We implemented that in the SGLang router and measured it. While doing so we found a second composition failure. The stock router **drops `cache_salt` entirely** on `/v1/chat/completions` and `/generate`, so the engine never sees it and per-tenant isolation is silently off for those endpoints.

With the patch:

- The salt reaches the engine on every endpoint we tested.
- Cross-tenant co-location falls from 100% to chance (~1/N).
- The timing signal stays at chance on both completions and chat.
- Same-tenant cache efficiency is unchanged (95% hit rate, same as the stock `cache_aware` router).

> **Upstream status (checked 2026-09-26; details in [related-work.md](related-work.md)).**
>
> - **Salt-aware routing is not a new mechanism.** smg, the successor to SGLang's gateway, merged the same idea as [smg#2435](https://github.com/smg-project/smg/pull/2435) on 2026-09-06, framed as a routing-efficiency fix. llm-d reportedly already seeds its prefix hashes with the salt.
> - **The salt drop was reported before**, as "lost parameters" ([sglang#21571](https://github.com/sgl-project/sglang/pull/21571), closed unmerged). It was fixed in `openai-protocol` 1.8.0.
> - **SGLang still ships the affected router.** Every SGLang release through v0.5.20, and `main`, bundles router 0.3.2 (`openai-protocol =1.0.0`). Both issues remain in what SGLang ships.
> - **What's new here** is the security evaluation: the salt drop disables tenant isolation, and salt-aware routing brings co-location to chance. This patch is the minimal backport for the router SGLang ships.

## Finding: the router drops `cache_salt` on chat and `/generate`

The router deserializes each request into a typed struct from the `openai-protocol` crate, then re-serializes that struct as the body it forwards to the worker (`router.rs`, `send_typed_request`). Unknown JSON fields survive only if the struct has a catch-all `#[serde(flatten)]` map:

| Endpoint | Router struct | `extra_key` | `cache_salt` |
|----------|---------------|-------------|--------------|
| `/v1/completions` | `CompletionRequest` | kept (catch-all map) | kept (catch-all map) |
| `/v1/chat/completions` | `ChatCompletionRequest` | **dropped** | **dropped** |
| `/generate` | `GenerateRequest` | kept (typed field) | **dropped** |
| `/v1/responses` | `ResponsesRequest` | dropped | dropped (from struct inspection; not tested) |

We checked this end to end with `routeleak/test_router_salt_passthrough.py`. Tenant A sends a long prefix with `cache_salt="tenant_A"`, then tenant B sends the same prefix with `cache_salt="tenant_B"`. Cached tokens seen by tenant B:

| Path | completions | chat | generate |
|------|-------------|------|----------|
| Direct to replica | 0 (isolated) | 0 (isolated) | 0 (isolated) |
| Stock router | 0 (isolated) | **1361 (shared)** | **1353 (shared)** |
| Salt-aware router | 0 (isolated) | 0 (isolated) | 0 (isolated) |

Through the stock router, a salted chat or `/generate` request is cached **unsalted**, so it is shared with every other tenant, including tenants that do salt. RQ2's result that "the engine salt kills the timing channel" holds only for `/v1/completions`. On chat, the dominant production endpoint, the full RQ1 timing leak comes back even for tenants who opted into isolation (AUC 1.000, 100% attacker cache hits; table below).

This differs from the RQ2 finding. RQ2 is a placement leak: the router ignores the salt when choosing a replica. This one is an isolation bypass: the router strips the salt before the engine can apply it.

## The patch

### 1. Forward the namespace fields (`openai-protocol.patch`, ~20 lines)

Add `extra_key: Option<String>` and `cache_salt: Option<String>` to `ChatCompletionRequest` and `ResponsesRequest`, and `cache_salt` to `GenerateRequest`. Each uses `skip_serializing_if = "Option::is_none"`, so requests without them serialize exactly as before.

### 2. Namespace the routing key (`sgl-model-gateway.patch`)

New module `src/routers/http/cache_namespace.rs` (~180 lines, about half of them tests):

- A `CacheNamespace` trait exposes `(extra_key, cache_salt)` for each request type. Completions read them from the catch-all map; the other types read the new typed fields.
- `scope_routing_text(req, text)` returns `text` unchanged when both are unset. Otherwise it returns `"\0" + blake3(extra_key, cache_salt) + "\0" + text`.

Design choices:

- **Mirror the engine.** SGLang 0.5.19's radix cache keys on `(extra_key, cache_salt, tokens)` and treats empty strings as unset. The router uses the same pair and the same empty-string rule, so the router and engine namespaces line up exactly.
- **Unsalted traffic is untouched.** Shared public prefixes keep full cross-tenant cache affinity. The regression check below confirms this.
- **Digest, not raw salt.** Raw salts never enter the prefix tree or the mesh-sync messages. Each field is length-prefixed before hashing, so `(extra_key="a", salt=None)` and `(None, "a")` get different namespaces.
- **Divergence at the root.** Two different namespaces share at most a few characters of the tree path. Their match rate is far below `cache_threshold` (0.5), so a cross-namespace request falls to the policy's least-loaded choice with a random tie-break.

Wiring (~25 lines, plus `cache_salt: None` in two test fixtures and a `[patch.crates-io]` entry that points at the vendored protocol crate):

- `router.rs`: `route_typed_request` calls `scope_routing_text` on the text it passes to the policy.
- `pd_router.rs`: the same call in the `/generate`, chat and completions handlers.
- gRPC Responses path (`conversions.rs`, `common.rs`): carries both fields through the Responses→Chat conversion and the tool loop.

Unit tests (5, in `cache_namespace.rs`) check:

- unsalted and empty-salt text is unchanged
- the same salt gives the same key
- distinct namespaces get distinct keys
- the raw salt does not appear in the key
- `cache_salt` on a chat request survives a deserialize/serialize round trip

### Build and run

```bash
scripts/build_router.sh        # applies patches to a clean v0.5.19 checkout, runs tests,
                               # writes build/sglang_router_rs.abi3.so (built inside the SGLang image)
ROUTER_SO=build/sglang_router_rs.abi3.so scripts/launch.sh cache_aware 4
scripts/run_defense.sh 4 100   # full evaluation below
```

`launch.sh` bind-mounts the patched core over the stock `sglang_router_rs.abi3.so`. The Python launcher and CLI flags are unchanged.

## Evaluation

**Setup:** sgpu9, 2× L40S, Qwen2.5-0.5B-Instruct, 4 replicas, `cache_aware` policy. The router is relaunched for every condition.

### Leak (RQ2 method, 100 trials per condition, victim and attacker use different salts)

> **Note (2026-11-11):** the salted TTFT AUCs below were measured with a client-side timing confound in `rq2_composition.py`, fixed in `f44ea26`. Re-measure them before citing "AUC at chance". Co-location and cache-hit results are unaffected. See [a100-reproduction.md](a100-reproduction.md#timing-a-harness-confound-and-a-residual-placement-signal).

| Router | Endpoint | AUC | Attacker cache hits | Co-location (positives) | 95% CI |
|--------|----------|-----|---------------------|-------------------------|--------|
| Stock | completions | 0.525 | 0% | **53/53 = 100%** | [0.93, 1.00] |
| Stock | chat | **1.000** | **100%** | n/a † | — |
| Salt-aware | completions | 0.448 | 0% | 10/57 = 18% | [0.10, 0.29] |
| Salt-aware | chat | 0.437 | 0% | 9/49 = 18% | [0.10, 0.31] |
| Salt-aware | completions, **no salt** | 1.000 | 100% | — ‡ | — |

† The stock router stored the victim's entry unsalted, so the operator probe (which uses the victim's salt) finds no replica. The 100% attacker hit rate is the direct evidence of sharing.  
‡ Unsalted traffic still shares the cache by design. Co-location isn't measurable here without polluting the cache (same caveat as RQ2).

Chance co-location with N = 4 replicas is 25%. Both salt-aware intervals include it. The placement is now independent of whether another namespace sent the same prefix.

### Efficiency (RQ5 method, 10 tenants × 20 requests, every tenant salted, same seed for all runs)

| Router / policy | Cache hit rate | Avg TTFT | p95 TTFT |
|-----------------|---------------|----------|----------|
| Stock `cache_aware` | 95.0% | 11.8 ms | 16.1 ms |
| **Salt-aware `cache_aware`** | **95.0%** | 12.1 ms | 17.7 ms |
| Stock `round_robin` | 80.0% | 11.7 ms | 17.1 ms |

The salt-aware router keeps the full same-tenant cache efficiency of `cache_aware`: each tenant's requests stay on one replica. `round_robin` loses the same 15 points as in RQ5.

**TTFT caveat:** with a 0.5B model the miss penalty is ~6 ms, and run-to-run TTFT differences of this size (±0.5 ms avg, ±1.5 ms p95) are noise. In this run `round_robin` even has the lowest average. Hit rate is the reliable efficiency metric at this scale. RQ5's +0.7 ms TTFT gap is similarly within noise, so a larger model is needed to show the TTFT cost of the non-affinity defenses.

### Security vs. efficiency (salted tenants, updated from RQ5)

| Defense | Salt reaches engine (chat) | Cross-tenant co-location | Timing AUC (chat) | Same-tenant hit rate |
|---------|---------------------------|--------------------------|-------------------|----------------------|
| Stock `cache_aware` | ❌ | 100% | 1.000 | 95% |
| Stock `round_robin` | ❌ | 0% sequential (RQ2), ≤1/N interleaved | not run* | 80% |
| **Salt-aware `cache_aware`** | ✅ | ~1/N (chance) | 0.437 | **95%** |

\* The stock router drops the chat salt under every policy, so under `round_robin` the victim's prefix is cached unsalted on whichever replica served it. In our sequential test, consecutive requests rotate to different replicas (RQ2: 0% co-location). Under interleaved traffic, a probe that lands on the victim's replica would get a hit. We did not run this condition. Only the salt-aware router both forwards the salt and routes on it.

## Limitations

1. **gRPC router not patched for routing.** The gRPC regular/PD paths route on tokens and have their own text extraction. We only carried the fields through the gRPC Responses conversion. The HTTP routers (regular and PD) are fully patched.
2. **`/v1/responses` passthrough not tested end to end.** The fields are added and forwarded, but the testbed only exercised completions, chat and `/generate`.
3. **Load-based placement is a residual channel.** A cross-namespace request goes to the least-loaded worker, and load depends on other tenants' traffic. That is RQ4's load channel and is out of scope for this patch.
4. **Unsalted traffic still leaks.** By design, the patch only isolates tenants who set a salt. Operators must salt by default for isolation to hold, and shared public prefixes remain fingerprintable (RQ4).
5. **Built against 0.3.2.** The patch targets the router SGLang ships. It does not cover SGLang `main`'s experimental KV-event router, which still ignores the salt.
6. **Small model, sequential workload.** Same as RQ5.
7. **Two safeguards smg#2435 has and ours lacks.**
   - Our patch counts the namespace marker toward the match ratio. The marker is ~66 characters, negligible against long prompts but not against very short ones.
   - It does not strip marker-like prefixes from unsalted keys. An unsalted request could only enter a tenant's subtree by reproducing the salt's digest, which requires knowing the salt; smg's stripping removes that reliance.

## Next steps

1. **Responsible disclosure.**
   - **SGLang:** the bundled router still drops the salt on chat and `/generate` and still routes without it. Ask them to move to a fixed gateway, backport (this patch), or warn users. The experimental KV-event router on `main` also ignores the salt.
   - **smg:** report the security side of the paths #2435 leaves unpartitioned (KV-event mode, gRPC).
2. **Evaluate smg#2435** with the same leak and efficiency harness, as a second salt-aware router.
3. Re-run the efficiency comparison with a larger model and concurrent load, to measure the TTFT cost of `round_robin` against salt-aware routing.
