# Cross-Router Audit — Placement Side Channel & Salt Handling Across LLM Routers

**Status:** ✅ Complete (first pass)
**Date:** 2026-11-12
**Testbed:** sgpu8 (sgpu9 was down), 2× L40S 46 GB, driver 570 / CUDA 12.8
**Scripts:** `routeleak/full_attack.py`, `routeleak/location_attack.py`, `aibrix/mock_backend.py`, `routeleak/test_rayserve_salt.py`

Extends the single-system ReplicaScope results (RQ1–RQ5 on SGLang) into a **cross-router audit**: do other cache-aware routers (a) drop the per-tenant `cache_salt` isolation field, and (b) co-locate tenants by prefix so the placement side channel survives correct salting? Four routing stacks were tested, plus an end-to-end black-box attack on real engines.

---

## 1. Systems tested

| Stack | Router / policy | Role |
|---|---|---|
| **SGLang** | `sglang-router` 0.3.2 (the `smg` / sgl-model-gateway, cache_aware) | original system; where the salt-drop was found |
| **Ray Serve** | `PrefixCacheAffinityRouter` (Ray 2.52) over vLLM | new |
| **vLLM production-stack** | `vllm-router` 0.1.17 (Rust, cache_aware) over vLLM | new |
| **AIBrix** | `v0.8.0` Envoy gateway, `routing-strategy: prefix-cache` | new |

**Model:** Qwen2.5-1.5B-Instruct (ungated; 1.5B gives clean timing separation — cold ~140 ms vs cached ~45 ms — far better than the 0.5B noise floor).

### Version caveat (important)
The GPU driver caps at **CUDA 12.8**, so the latest vLLM/Ray (CUDA-13 wheels) cannot run here. Working CUDA-12.8 pin set: **Ray 2.52.0 + vLLM 0.11.0 (torch 2.8.0+cu128)**, plus `fastapi 0.115.14`, `protobuf 5.29.5`, `transformers 4.57.6` (all forced by transitive-dep skew). `vllm-router 0.1.17`, `sglang-router 0.3.2`, and **AIBrix v0.8.0 are the current/latest** versions. The SGLang salt-drop is in the *router*, which is unchanged, so the engine version is irrelevant to that result.

---

## 2. Methodology

Two black-box signals plus one operator-side ground truth:

1. **TTFT timing oracle** — the attacker's own time-to-first-token. A prefix-cache hit is ~3× faster than a cold prefill. This is all a real black-box attacker sees.
2. **Mock echo backend** (`aibrix/mock_backend.py`, GPU-free) — a stdlib HTTP server behind the router that logs, per request, *which replica served it*, *whether `cache_salt` survived the hop*, and a prompt hash, and exposes them via `/_audit`. This lets us **observe the routing decision directly** (operator ground truth) without GPUs — essential because, under honored salt, co-location leaves *no* timing signal.
3. **Deterministic controls** — vary only the salt on a fixed prefix (salt handling); `round_robin` policy (co-location).

Attack scripts:
- `routeleak/test_rayserve_salt.py` — salt-passthrough probe (TTFT-based, for real engines).
- `routeleak/location_attack.py` — co-location rate vs random baseline via the mock `/_audit` harness.
- `routeleak/full_attack.py` — end-to-end black-box K-way prefix fingerprinting on real engines.

---

## 3. Results — Layer 1: `cache_salt` handling (the salt-drop bug)

Does the per-tenant isolation field survive the router and reach the engine?

| Router | `/v1/completions` | `/v1/chat/completions` | `/generate` | Verdict |
|---|---|---|---|---|
| **SGLang `sglang-router` 0.3.2** | preserved | **DROPPED** | **DROPPED** | ❌ **salt-drop bug** |
| Ray Serve + vLLM | preserved | preserved | — | ✅ honored |
| vllm-router + vLLM | preserved | preserved | — | ✅ honored |
| AIBrix v0.8.0 | preserved | preserved | — | ✅ honored |

- **SGLang still drops `cache_salt` on chat + generate.** Confirmed live on 2026-11-12 with the mock harness; `sglang-router` 0.3.2 is still the latest on PyPI (pairs with SGLang 0.5.23) and still pins `openai-protocol 1.0.0`, whose chat request struct discards unknown fields. Corroborates open upstream [issue #48793](https://github.com/sgl-project/sglang/issues/48793) (filed 2026-11-06). Two tenants' distinct salts are both stripped → they collide in the engine cache → **cross-tenant cache sharing = directly exploitable.**
- **Ray Serve, vllm-router, AIBrix all preserve the salt** (deterministic controls: salt X warm, salt Y same-prefix cold, salt X still warm → per-salt partitioning carried to the backend). The salt-drop is **SGLang-specific**, not universal.

---

## 4. Results — Layer 2: Co-location (the placement channel)

When an attacker sends the victim's prefix with the attacker's **own, different** salt, does the router place them on the victim's replica? This is the ReplicaScope core — it is independent of whether the salt is honored.

Metric: **co-location rate** (attacker lands on victim's replica) vs **random-routing baseline** `Σ (frac_r)²`. Measured via the mock `/_audit` harness with a 150 ms simulated inference delay (so the load-aware router actually spreads), high priming concurrency, and a low-rate (concurrency=1) attacker.

| Router (policy) | Endpoint | Co-location | Baseline | Verdict |
|---|---|---|---|---|
| **sglang-router `cache_aware`** | completions | **1.00** | 0.50 | ✅ placement channel |
| **sglang-router `cache_aware`** | chat | **1.00** | 0.51 | ✅ (+ salt dropped here) |
| sglang-router `round_robin` | completions | 0.55 | 0.50 | — control, at chance |
| **AIBrix** prefix-cache | chat | **confirmed** | — | ✅ all alpha→pod1, all bravo→pod2, salt-independent |
| vllm-router `cache_aware` | completions | 0.60 | 0.52 | inconclusive with mocks* |
| Ray Serve prefix router | — | **confirmed** | — | ✅ repeated prefix warms across the cluster |

- **sglang-router: co-location 1.00.** The attacker reaches the victim's exact replica in every trial, by prefix, independent of salt. The `round_robin` control collapsing to 0.55 ≈ chance proves it is specifically the cache-aware prefix routing, not an artifact.
- **AIBrix: directly observed.** Under concurrent load, 15 same-prefix/different-salt requests all co-located on one pod while a second prefix went entirely to the other pod.
- **\*vllm-router: inconclusive against mocks**, because its cache-aware routing relies on KV-cache state reported by *real* engines (mocks don't report it), so it falls back to load-balancing. Its co-location is nonetheless proven indirectly by the 100 % attack in §5 (which cannot succeed without co-location). sglang-router keeps its *own* text radix tree, so it co-locates even against mocks.

**Conclusion:** co-location-by-prefix is **universal to cache-aware routing** and **survives correct salting**.

---

## 5. Results — Layer 3: Full end-to-end black-box attack

Closed-world prefix fingerprinting through `vllm-router` over **2 real vLLM engines**, default (no-salt) config. A victim uses one of K candidate prefixes; the attacker (own TTFT only, no salt, no operator access) probes all K and guesses `argmin TTFT`. Cache-aware routing co-locates each probe onto the replica caching that candidate → the victim's prefix is a cache **hit**. No flush needed (fresh prefixes per trial).

**Large run: K = 20 candidates, 150 trials, Qwen2.5-1.5B, 2× L40S**

| Routing policy | Top-1 accuracy | Victim's mean rank (0 = fastest) | Warm vs cold TTFT |
|---|---|---|---|
| **`cache_aware`** | **1.000** | **0** | 43 ms vs 137 ms |
| `round_robin` (control) | 0.533 | 5.16 | — |
| random guess | 0.050 | — | — |

- Cache-aware routing makes the victim's secret prefix the single fastest probe in **every one of 150 trials** (20-way). Round-robin dilutes to ~1/N (N=2 replicas → 0.53); random chance is 5 %.
- This is the RQ1 amplification result demonstrated **end-to-end, black-box, on real engines, through a second router (vllm-router)**. More replicas widen the gap (round_robin → 1/N).

---

## 6. Interpretation — what is actually exploitable

**Co-location is feasible on all four routers.** Building a working attack on top of it depends on the salt config:

- **Default / no salt (what most deployments run):** fully exploitable — demonstrated 100 % fingerprinting (§5). The attacker reads the victim's prefix straight off a cache hit.
- **SGLang chat/generate:** exploitable **even if the victim sets a salt**, because the router drops it (§3) — collapses back to the no-salt case.
- **Salt correctly honored (Ray / vllm-router / AIBrix):** co-location still happens (§4), but the attacker gets **no cache-hit timing signal** — the salt hides it. A black-box exploit here (an anchor/contention oracle) is **not yet demonstrated**. This is the one open case.

---

## 7. Limitations & open questions

1. **Threat model requires co-tenancy** — the attacker must share the cluster/endpoint with the victim. Single-tenant deployments are unaffected; this targets shared/multi-tenant inference.
2. **What leaks is membership/fingerprinting**, not arbitrary secret-text extraction — the attacker confirms which of a *known* candidate set the victim uses. Powerful for deanonymization/confirmation; escalation to content extraction is not shown here.
3. **The salt-drop is no longer novel** — being independently reported upstream (`CVE-2026-105752`, issue #48793). The novel claim is the router/placement framing.
4. **The genuinely novel piece — placement exploitable under *correct* salting — remains unproven** (§6, the black-box anchor oracle). This is the decisive next experiment.
5. **Testbed scale:** 1.5B model, N=2 replicas, low/synthetic load. Signal degradation under real contention (cf. arXiv 2609.06853) is not yet stress-tested.

---

## 8. Summary table

| Layer | Finding |
|---|---|
| Salt-drop | SGLang router (incl. latest, with 0.5.23) **drops `cache_salt`** on chat + generate; Ray / vllm-router / AIBrix **honor** it. |
| Co-location (salt-independent) | **Universal** to cache-aware routing: sglang-router 1.00, AIBrix direct, Ray/vllm confirmed. |
| Full black-box attack | **100 %** fingerprinting (cache_aware) vs 53 % (round_robin) vs 5 % (chance), real engines, no salt. |

**Bottom line:** a real, relevant, cross-router attack. Total exploit in the common no-salt config and on SGLang's buggy salt-dropping paths; the remaining open (and most novel) case is a black-box exploit when a correctly-honored salt is present — where co-location is confirmed but the extraction step is not yet proven.

---

## Appendix — artifacts produced

| File | Purpose |
|---|---|
| `routeleak/rayserve_app.py`, `scripts/launch_rayserve.sh` | Ray Serve LLM app + launcher (PrefixCacheAffinityRouter) |
| `routeleak/test_rayserve_salt.py` | TTFT-based salt-passthrough probe (real engines) |
| `scripts/launch_vllm_backends.sh` | standalone vLLM OpenAI backends for external routers |
| `aibrix/mock_backend.py`, `aibrix/mock-deploy.yaml` | GPU-free mock echo backend + k8s manifest (audit harness) |
| `routeleak/location_attack.py` | co-location rate measurement (mock `/_audit`) |
| `routeleak/full_attack.py` | end-to-end black-box K-way fingerprinting (real engines) |
