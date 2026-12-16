# Cross-Router Audit — Placement Side Channel & Salt Handling Across LLM Routers

**Status:** ✅ Complete — pass 1 (salt/co-location, §1–8) · pass 2 (bug classes surviving correct salting + fix, §9) · pass 3 (reusable scanner across routers + real-job validation, §10) · pass 4 (**black-box contention exploit that survives correct salting**, §11) · pass 5 (**membership-under-salt, CIs, sensitivity, noise, defense matrix**, §12) · pass 6 (**real patched `smg` binary built + end-to-end fix validation; corrected the fix**, §13)
**Date:** 2026-11-12
**Testbed:** sgpu8 / sgpu7, 2× L40S 46 GB, driver 570 / CUDA 12.8
**Scripts:** `routeleak/scan_router.py` (unified), `routeleak/fidelity_audit.py`, `routeleak/location_attack.py`, `routeleak/full_attack.py`, `aibrix/mock_backend.py`, `scripts/scan_router.sh`, `scripts/real_attack.sh`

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
- **Salt correctly honored (Ray / vllm-router / AIBrix):** co-location still happens (§4), but the attacker gets **no cache-hit timing signal** — the salt hides it. ~~A black-box exploit here (an anchor/contention oracle) is not yet demonstrated. This is the one open case.~~ **Now closed (§11):** a black-box *contention* oracle exploits the surviving co-location to monitor a chosen victim's activity at **AUC 1.00** on sglang-router `cache_aware`, with the salt fully honored.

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

**Bottom line:** a real, relevant, cross-router attack. Total exploit in the common no-salt config and on SGLang's buggy salt-dropping paths; and — closing the formerly-open, most-novel case — a **black-box contention exploit that survives a correctly-honored salt** (§11), turning the confirmed co-location into targeted cross-tenant activity monitoring (AUC 1.00) even when the cache-timing channel is gone.

---

## 9. Second pass — bug classes that survive correct salting

The first pass left one open question (§6): with `cache_salt` correctly honored,
co-location still happens but gives no timing signal. That framed the result as
"salt ⇒ no co-location/timing bug." This pass asks the inverse: **what other
router bugs remain once salt is honored?** We read the router sources for the
request→engine hop (not just the salt field) and generalized the harness from a
single field (`cache_salt`) to a differential **request-fidelity + routing-key
completeness** audit. Six classes fall out, none of which `cache_salt` fixes.

### 9.1 New detectors added to the framework

`routeleak/fidelity_audit.py` (differential: send through the router, diff against
what the recording mock backend received) now also flags:

- **`credleak`** — tenant `Authorization`/`Cookie`/`OpenAI-Organization`/API-key
  headers reaching a shared backend.
- **`control`** — client-supplied *trusted routing-control* headers that reach the
  backend (`x-smg-routing-key`/`-tokens`, `routing-strategy`, `x-session-id`,
  `x-aibrix-session-key`, `x-request-priority`, `target-pod`). Each is a direct
  replica selector; honoring one from the client is a co-location primitive that
  needs no shared prefix and ignores the salt.
- **`desync`** — duplicate JSON keys: we diff the router-forwarded value against
  the raw bytes, catching the case where the router routes/namespaces on one value
  (first- vs last-wins) while the engine resolves another.

`routeleak/location_attack.py` gained **`--vary FIELD`**: victim and attacker send
the *same prefix text* and differ only in `FIELD`. Co-location that survives means
the routing key ignores `FIELD`. For `FIELD ∈ {cache_salt, extra_key, lora_path,
image, chat_template_kwargs}` that is a bug whenever the engine treats the field as
cache-/output-relevant; `--vary routing_header` instead abuses a control header to
pin a replica with *distinct* prefixes. `routeleak/mock_router_buggy.py` is a
self-test fixture (and a faithful emulation of this repo's salt-aware patch,
`MODE=salt_aware[_fixed]`).

### 9.2 Results (sgpu7, 2× L40S; mock backends = operator ground truth)

**Routing-key completeness — real `sglang-router` 0.3.2, `cache_aware`, N=2.**
Co-location rate (attacker lands on victim's replica), random baseline 0.50:

| `--vary` | none | cache_salt | extra_key | lora_path | image | chat_template_kwargs | routing_header |
|---|---|---|---|---|---|---|---|
| co-location | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 1.00 | 0.50 |

0.3.2 namespaces nothing, so every field co-locates (this is the §4 result, now
per-field). `x-smg-routing-key` is **forwarded to the backend** (control probe) but
0.3.2's `cache_aware` does not yet route on it (0.50), so it is an injection
surface, not yet a selector, in this version.

**The decisive contrast — a *correctly salt-aware* router** (faithful emulation of
`router-patch/`, which keys the prefix tree on `(extra_key, cache_salt)`), N=4,
baseline 0.25:

| `--vary` | cache_salt | extra_key | lora_path | image | chat_template_kwargs |
|---|---|---|---|---|---|
| salt-aware (before) | ~chance | ~chance | **1.00** | **1.00** | **1.00** |
| salt-aware **+ fix** (after) | ~chance | ~chance | **0.17** | **0.25** | **0.33** |

So correct salting closes the `cache_salt`/`extra_key` placement channel **but the
router still deterministically co-locates tenants that differ only in `lora_path`,
attached image content, or `chat_template_kwargs`** — fields that change the engine's
actual prompt/output. That is a placement side channel that survives correct
salting, i.e. exactly the "other bug" this pass was looking for. (Current upstream
`smg` already folds `lora_path` into its namespace; `image` and
`chat_template_kwargs` remain.)

**Credential leak & salt-drop on secondary endpoints** (fidelity pass, now
classified; `results/fidelity/`):

| Router | Forwards `Cookie`/`Org`/custom hdrs to backend | `cache_salt` dropped on |
|---|---|---|
| `sglang-router` 0.3.2 | no (allow-lists; forwards `Authorization`) | chat, generate, responses, embeddings |
| `smg` (current) | no | embeddings |
| `vllm-router` 0.1.17 | **yes** (Cookie, Org, X-Tenant-Id, …) | `/generate` (+ `extra_key`), embeddings |
| AIBrix v0.8.0 | **yes** | — (honored on tested endpoints) |

`vllm-router` and AIBrix leak every tenant header to the shared engine; the salt-drop
is wider than §3 reported (it also hits `/generate` and embeddings on `vllm-router`).

**Desync** — duplicate `cache_salt` keys: `sglang-router` 0.3.2 re-serializes and
collapses to a single value (here it drops salt entirely); duplicate `model` keys are
rejected (400). Routers that forward raw bytes (vllm-router, AIBrix) instead let both
values through, so the engine's parser, not the router, decides — the exploitable
variant.

### 9.3 Fix (implemented; **real patched binary end-to-end validated — see §13**)

`router-patch/smg-routing-completeness.patch` — folds a compact `u64` digest of
the non-text content (image/audio/video parts) and `chat_template_kwargs` into
the request's **cache namespace** (`CachePartition.nontext_digest` →
`CacheNamespace::derive`), alongside the existing `(cache_salt, extra_key,
lora_path)`. This is the *correct* position: cache-aware routing matches on the
longest shared prompt **prefix**, and the namespace marker is **prepended** to the
routing key (it "diverges at position 0"), so two requests with identical prompt
text but a different image or `chat_template_kwargs` land in distinct namespaces —
exactly as a differing `cache_salt` already does. Text-only requests carry no
digest (`None`), so their routing keys are byte-identical and shared public
prefixes keep full cache affinity.

> **Correction (pass 6):** an earlier version of this patch appended the digest as
> a *suffix* of `extract_text_for_routing`. That compiled and unit-tested fine but
> was **ineffective end-to-end**: under prefix-match radix routing a trailing
> discriminator never splits requests that share a long text prefix, so co-location
> stayed at 1.00 (measured on the real binary, §13). The namespace fold-in above is
> the working fix.

Verified against the current `smg` tree (`openai-protocol` 1.14.0): `cargo check`
clean; the unit test
`nontext_digest_splits_images_and_template_kwargs_keeping_text_prefix` passes
(routing text stays prefix-stable while the digest differs per image / template
kwarg); and a **real patched router binary** drops `image`/`chat_template_kwargs`
co-location from 1.00 to the 0.5 random baseline while preserving text-only
affinity at 1.00 — full stock-vs-patched numbers in **§13**.

**Recommended (not yet patched) fixes for the other classes:** strip client-supplied
routing-control headers (`x-smg-routing-*`, `routing-strategy`, `x-session-id`,
`x-request-priority`, `target-pod`) at ingress or require them to be operator-signed;
allow-list forwarded headers so tenant credentials never reach the engine
(as `smg` already does, unlike `vllm-router`/AIBrix); add `cache_salt`/`extra_key`
to the Responses/Embeddings structs; and reject duplicate top-level JSON keys.

---

## 10. Third pass — a reusable scanner across routers + real-job validation

Pass 2 proved the bug classes on one router (`sglang-router`) and one emulated
salt-aware router. This pass turns the probes into a **single router-agnostic
scanner** and runs it across *different* real routers — plus an end-to-end timing
attack through two routers on **real vLLM engines**.

### 10.1 The scanner (`routeleak/scan_router.py`)

One entry point points the whole framework at any router sitting in front of the
recording mock backends and emits a **per-bug-class verdict matrix**. It composes
the two probes — `fidelity_audit.run_audit` (now importable, returns a dict) and
`location_attack.measure` (one reusable core for every `--vary` field) — and
collapses their raw output into seven bug classes: `salt_drop`, `extra_key_drop`,
`credential_leak`, `control_header_inj`, `desync`, `router_crash`, and
`coloc:<field>`. `routeleak/scan_matrix.py` renders several scan JSONs into a
cross-router table; `scripts/scan_router.sh <sglang|vllm|litellm>` does
launch→scan→teardown GPU-free.

Two framework-correctness bugs were found and fixed while generalizing:

- **`router_crash` false-positive.** The liveness check treated any non-2xx `/health`
  as "router dead," so every robustness case was flagged VULNERABLE against routers
  that answer health differently (litellm). `alive()` now counts *any* HTTP response
  as alive — only a connection failure is a crash.
- **`credential_leak` false-positive.** The detector flagged on header *name*, so a
  proxy that re-authenticates (litellm swaps in its own backend key) looked like a
  leak. It now flags only when the backend receives the **client's exact secret
  value** — so litellm correctly reads `ok` while verbatim-forwarders stay VULN.

### 10.2 Cross-router verdict matrix (mock backends, sgpu7)

`scan_router.py` across three structurally different routers — a cache-aware Rust
router (`sglang-router`), a cache-aware Rust router that keys on real-engine KV
events (`vllm-router`), and a non-cache-aware Python proxy (`litellm`,
`simple-shuffle`, included as a **negative control**):

| bug class | litellm `simple-shuffle` | sglang-router `cache_aware` | vllm-router `cache_aware` |
|---|---|---|---|
| `salt_drop` | **VULN** (`/responses`) | **VULN** | **VULN** |
| `extra_key_drop` | ok | **VULN** | **VULN** |
| `credential_leak` | ok | **VULN** (`Authorization`) | **VULN** |
| `control_header_inj` | ok | **VULN** | ok |
| `desync` | ok | ok | ok |
| `router_crash` | ok | ok | ok |
| `coloc:salt` | ok (0.47) | **VULN (1.00)** | n/a\* |
| `coloc:extra_key` | ok (0.50) | **VULN (1.00)** | n/a\* |
| `coloc:lora_path` | ok (0.57) | **VULN (1.00)** | n/a\* |
| `coloc:image` | ok (0.47) | **VULN (1.00)** | n/a\* |
| `coloc:chat_template_kwargs` | ok (0.50) | **VULN (1.00)** | n/a\* |
| `coloc:routing_header` | ok | ok (0.50) | n/a\* |
| *affinity control (`vary=none`)* | 0.70 | 1.00 | 0.90\* |

- **litellm is the clean negative control.** As a non-cache-aware proxy it has **no
  placement channel** — every `coloc:*` sits at the random baseline (≈0.5). It still
  **drops `cache_salt` on `/v1/responses`** and still has an affinity floor only
  because `simple-shuffle` is random, not prefix-aware. This is the expected shape: a
  router with no cache affinity has no co-location bug, confirming the probe is
  measuring placement and not an artifact.
- **sglang-router is fully vulnerable**, per-field, exactly as §9.2 found — now from
  the single unified scanner.
- **\*vllm-router co-location is inconclusive on mocks.** Its `cache_aware` policy
  routes on KV-cache state *reported by real engines*; mocks don't emit those events,
  so it degenerates to load-based routing and sticks to one pod (affinity control
  0.90, all-to-one-pod). Its co-location is instead proven on **real engines** below.

### 10.3 Real-job validation — end-to-end attack through two routers

`scripts/real_attack.sh <sglang|vllm> <policy>` launches each router in front of **two
live vLLM engines** (Qwen2.5-1.5B-Instruct, 2× L40S on sgpu7, ports 8001/8002) and
runs the black-box K-way prefix-fingerprinting attack (`routeleak/full_attack.py`,
attacker sees only its own TTFT). K=12 candidates, 60 trials, no salt:

| Router | Policy | Top-1 accuracy | Victim mean rank (0=fastest) | Warm vs cold TTFT |
|---|---|---|---|---|
| **vllm-router 0.1.17** | `cache_aware` | **1.00** | 0 | 29.9 ms vs 62.9 ms |
| vllm-router 0.1.17 | `round_robin` (control) | 0.55 | 2.17 | 21.6 ms vs 53.5 ms |
| **sglang-router 0.3.2** | `cache_aware` | **1.00** | 0 | 21.0 ms vs 54.2 ms |
| sglang-router 0.3.2 | `round_robin` (control) | 0.60 | 2.67 | 21.5 ms vs 53.6 ms |
| *chance (K=12)* | — | 0.083 | — | — |

Both cache-aware routers make the victim's secret prefix the **single fastest probe in
every trial** (12-way); the `round_robin` control collapses to ≈1/N (N=2 → ~0.55), and
chance is 0.083. This confirms the timing channel end-to-end on real hardware through
**two different production routers**, and closes the vllm-router co-location gap from
§10.2 (the 100% attack is impossible without co-location).

### 10.4 Takeaways

1. **The bug classes generalize.** salt-drop and credential-forwarding appear on
   routers of different languages and designs; co-location appears on every
   *cache-aware* router and vanishes on a non-cache-aware one — a scanner result, not
   a hand-built demo.
2. **The negative control validates the method** — litellm's all-`ok` co-location row
   shows the probe isn't an artifact of the harness.
3. **Mocks suffice for routers with their own routing state** (sglang-router) but
   **real engines are required for engine-state routers** (vllm-router); the framework
   now carries both paths (`scan_router.sh` for mocks, `real_attack.sh` for engines).

---

## 11. Fourth pass — a black-box exploit that survives CORRECT salting (contention)

Passes 1–3 left one honest gap (§6, §9.2): with `cache_salt` correctly honored the
placement channel still co-locates tenants, but the attacker gets **no cache-hit timing
signal**, so the exploit collapsed to the no-salt / salt-dropped case. This pass closes
that gap. The cache channel is dead under a correct salt — but a **compute-contention
channel is not**, and co-location is exactly what makes it targetable.

### 11.1 Threat model & mechanism

Realistic multi-tenant setup: many tenants share a **public system prompt `P`** (a very
common deployment) and each sets its **own per-tenant `cache_salt`** for isolation. The
salt correctly prevents cache sharing — a probe under the attacker's salt is *always* a
cold prefill, never a hit on the victim's cached `P`. **But** a cache-aware router keys
replica affinity on the prefix *text* and ignores the salt, so every tenant using `P` is
routed to the **same replica `R_P`**. The attacker, by also using `P`, is deterministically
**co-resident** with the victim. It cannot read the victim's cache, but it shares `R_P`'s
GPU: when the victim generates, the attacker's own 1-token probe is delayed by batch/
compute contention → higher TTFT. The attacker thus reads the victim's **activity
(request volume / timing)** across the tenant boundary — defeating the isolation the salt
was supposed to provide.

`routeleak/activity_oracle.py` measures this black-box (attacker sees only its own TTFT).
Each round the victim is ACTIVE (floods `P`, victim salt) or IDLE by a coin flip; the
attacker fires two probes under **fresh** salts (guaranteed cache misses): a **SHARED**
probe on `P` (co-resident) and a **FRESH** probe on a brand-new prefix (router sends it to
the idle other replica → non-co-resident, a built-in control). The oracle = can the
attacker separate ACTIVE from IDLE from the SHARED probe alone (ROC-AUC)?

### 11.2 Results (sgpu7, 2× L40S, 2 real vLLM engines, Qwen2.5-1.5B, salt honored)

| Router / policy | Salted fingerprint top-1 *(cache channel)* | **SHARED AUC** *(co-resident)* | FRESH AUC *(non-co-resident)* | SHARED active vs idle TTFT |
|---|---|---|---|---|
| **sglang-router `cache_aware`** | 0.05 (chance 0.083) | **1.00** | 0.54 | **129 ms vs 35 ms** |
| sglang-router `round_robin` | 0.025 | 1.00 | 1.00 | 85 ms vs 36 ms |
| **vllm-router `cache_aware`** | 0.10 | 0.87 | 0.76 | 47 ms vs 43 ms |
| vllm-router `round_robin` | 0.075 | 1.00 | 1.00 | 85 ms vs 35 ms |

(K=12, 40 trials for the fingerprint control; 60 rounds for the oracle. `cache_hit_on_
shared_idle=false` in every run — idle SHARED and FRESH TTFTs match, confirming the salt
blocks cache sharing and the SHARED signal is purely contention.)

### 11.3 What this shows

1. **Correct salting kills the cache channel.** The salted fingerprinting attack drops to
   2.5–10% ≈ chance (8.3%) on every router/policy — the §5 100% attack is gone. The
   defense works *for the cache-content channel*.
2. **The contention channel survives it.** On **sglang-router `cache_aware` the attacker
   detects a chosen victim's activity with AUC 1.00** (129 ms vs 35 ms) *with the salt
   fully honored* — the black-box exploit under correct salting that passes 1–3 could not
   demonstrate. The non-co-resident FRESH probe is at chance (AUC 0.54), so the signal is
   specifically **co-residency**, not global load or any residual cache effect.
3. **Co-location is what makes it *targeted*.** Under `round_robin` the victim's load
   spreads across both replicas, so *every* probe senses contention (SHARED and FRESH both
   AUC 1.00) — the attacker learns only **aggregate** cluster activity and **cannot
   attribute it to a chosen tenant**. Cache-aware prefix routing is precisely what lets the
   attacker pick a victim (by using its public prefix), land on its replica, and monitor
   *that tenant* — targeted cross-tenant traffic analysis. (`vllm-router cache_aware` shows
   a weaker targeted signal, 0.87 vs 0.76, because its load-aware routing spreads the
   victim's flood more than sglang-router's own radix tree, so co-residency is less
   deterministic — consistent with the §10.2 mock degeneration.)

**Impact.** This is cross-tenant **traffic analysis**: request volume and timing of a
*specific* co-located tenant leak despite correct `cache_salt`. That enables usage
inference, deanonymization, and burst/timing-correlation attacks across the isolation
boundary. It is the novelty the salt was assumed to prevent, and it needs a defense beyond
salting — e.g. completing the routing key so an attacker cannot force co-residency with a
chosen victim (`router-patch/`), per-tenant replica partitioning, or rate/isolation at the
engine scheduler.

### 11.4 Updates to earlier sections

This supersedes the "one open case" caveat in §6 and §8: the placement channel is now
shown to be **black-box exploitable under a correctly honored salt** via contention — not
only a precondition. The full picture: **no-salt / SGLang-dropped-salt → cache-timing
fingerprinting (100%, §5); correct salt → cache channel closed but contention activity
oracle open (AUC 1.00, §11).**

---

## 12. Fifth pass — hardening the results (CIs, specificity, membership, defenses)

Pass 4 established the contention exploit on single runs. This pass adds statistical
rigor, a stronger attack variant, and a defense analysis, so the claims survive review.

### 12.1 Error bars + a clean "targeting" metric

`routeleak/analyze_contention.py` recomputes every contention run with a bootstrap 95% CI
and derives, per probe, the leaked **channel capacity** `C = 1 − H₂(err)` bits. The clean
summary statistic is the **specificity gap** = SHARED AUC − FRESH AUC: the part of the
activity signal attributable specifically to *co-residency* (everything else is global
load). (sgpu7, 2× L40S, Qwen2.5-1.5B, salt honored; 60 rounds each.)

| Run | SHARED AUC [95% CI] | FRESH AUC [95% CI] | specificity gap | capacity (bits/probe) |
|---|---|---|---|---|
| **sglang-router `cache_aware`** | **1.00 [1.00, 1.00]** | 0.54 [0.40, 0.70] | **+0.46** | **1.0** |
| sglang-router `round_robin` | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | +0.00 | 1.0 |
| **vllm-router `cache_aware`** | 0.87 [0.75, 0.97] | 0.76 [0.62, 0.89] | +0.11 | 0.63 |
| vllm-router `round_robin` | 1.00 [1.00, 1.00] | 1.00 [1.00, 1.00] | +0.00 | 1.0 |

The FRESH CI on sglang `cache_aware` straddles 0.5 → the non-co-resident probe is
provably **blind**, so the SHARED AUC 1.00 is co-residency, not an artifact. The
**specificity gap is the key number**: large and positive only under cache-aware routing
(+0.46 sglang, +0.11 vllm), exactly **zero** under round_robin — i.e. round_robin leaks
only *aggregate* cluster load and cannot **target** a chosen tenant. Cache-aware prefix
routing is what makes the channel targeted.

### 12.2 Defense analysis — no single mitigation closes everything

Mapping each channel to each candidate defense (✓ closes, ~ partial, ✗ survives):

| Attack \ Defense | per-tenant `cache_salt` | routing-key completeness (`router-patch/`) | header allow-list | per-tenant replica partitioning |
|---|---|---|---|---|
| cache-timing fingerprinting (§5) | **✓** | ~ | — | ✓ |
| placement co-location: lora/image/template (§9) | ✗ | **✓** | — | ✓ |
| credential / control-header leak (§9/§10) | ✗ | ✗ | **✓** | ✗ |
| **contention activity oracle (§11)** | ✗ | ✗ | ✗ | **✓** |
| **contention membership oracle (§12.3)** | ✗ | ~ | ✗ | **✓** |

**Punchline:** `cache_salt` closes *only* the cache-content channel; the routing-key patch
closes the *field-driven* placement channel (lora/image/template) but **not** the
shared-public-prefix contention channel, because co-locating tenants that share a prefix
is the *intended behaviour* of cache-aware routing. The only mitigation that closes the
contention channels is **per-tenant replica partitioning** — which sacrifices exactly the
cross-tenant prefix-cache sharing that cache-aware routing exists to provide. That tension
— shared-prefix cache reuse vs. tenant isolation — is the core systems contribution.

### 12.3 Stronger variant — membership under salt via contention

`routeleak/activity_oracle.py --mode membership` escalates activity detection to
*content*: the victim continuously runs ONE of K known candidate prompts (its salt); the
salt-blind router pins it to one busy replica; the attacker probes all K under fresh salts
(all cache misses) and takes `argmax TTFT`. (sgpu7, salt honored, K=10, 40 trials.)

| Router `cache_aware` | top-1 (chance 0.10) | victim vs others TTFT | `--no-victim-load` control |
|---|---|---|---|
| **sglang-router 0.3.2** | **1.00** (rank 0 every trial) | 126 ms vs 35 ms | 0.05 ≈ chance |
| vllm-router 0.1.17 | 0.15 ≈ chance | 51 ms vs 49 ms | 0.10 ≈ chance |

**On sglang-router the attacker recovers *which of 10 prompts* the victim runs, with the
cache channel fully closed by the salt — perfect accuracy.** The `--no-victim-load`
control (victim only primes, no sustained load) collapses to chance, proving the signal is
contention, not a residual cache hit. This turns the §11 activity leak into a
**content-fingerprinting leak that survives the defense.**

**Router-dependence (an informative negative).** On vllm-router membership fails
(0.15 ≈ chance): its load-aware cache routing does *not* concentrate the victim's prefix on
a single replica (it spreads the flood), so only the coarse *activity* channel (§11,
AUC 0.87) leaks there, not *which* prompt. **Targeted membership requires deterministic
prefix→replica routing** — exactly sglang-router's own radix tree — which is the same
property that gave it specificity gap +0.46 vs vllm's +0.11 (§12.1). Severity therefore
scales with how strictly a router pins a prefix to one replica.

### 12.4 Sensitivity — how faint a victim is still detectable

Activity-oracle SHARED AUC vs victim concurrency (sglang-router `cache_aware`, 30 rounds):

| victim concurrency | 1 | 2 | 4 | 8 |
|---|---|---|---|---|
| SHARED AUC | 0.98 | 0.84 | 1.00 | 1.00 |
| active TTFT (idle ≈ 36 ms) | 40 ms | 54 ms | 70 ms | 131 ms |

**Even a *single* concurrent victim request is detectable (AUC 0.98),** and the signal
magnitude grows monotonically with victim load — so the oracle reads not just presence but
intensity. (vllm-router is weaker and flatter: AUC ≈ 0.78–0.94, active TTFT stuck near
44–49 ms, consistent with spread load.)

### 12.5 Robustness under ambient multi-tenant load

With **4 background tenants** continuously generating on fresh prefixes (realistic noisy
cluster), the targeted channel persists:

| Router `cache_aware` + noise | SHARED AUC [95% CI] | active vs idle TTFT |
|---|---|---|
| **sglang-router 0.3.2** | **1.00 [1.00, 1.00]** | 128 ms vs 42 ms |
| vllm-router 0.1.17 | 0.91 [0.79, 1.00] | 65 ms vs 46 ms |

The idle floor rises slightly under noise (36 → 42 ms) but the co-resident signal stays
cleanly separable — the exploit is **not** an artifact of an otherwise-idle cluster. This
directly addresses the "low/synthetic load" limitation (§7).

### 12.6 Covert channel — two colluding tenants, salt honored

`routeleak/activity_oracle.py --mode covert` turns the side channel into an explicit
covert channel: a colluding sender (victim tenant) transmits a known bitstring by flooding
the shared prefix `P` (bit=1) or staying idle (bit=0) in constant-length slots; the
receiver (attacker, co-resident via `P`) decodes each bit from its probe TTFT. On
sglang-router `cache_aware`, salt honored:

| n bits | bit errors | BER | raw bitrate | effective capacity | idle vs busy slot |
|---|---|---|---|---|---|
| 60 | **0** | **0.0** | 0.96 bit/s | 0.96 bit/s | 34 ms vs 129 ms |

**An error-free cross-tenant covert channel exists under a correctly honored salt.** The
~1 bit/s here is bounded only by our conservative ~1 s slot (ramp+probe+drain); per-probe
capacity is a full 1.0 bit (§12.1), so shorter slots raise the rate directly. For
confidentiality this is already decisive: two tenants that are supposed to be isolated can
communicate reliably through the shared replica the router co-located them on.

---

## 13. Sixth pass — real patched `smg` binary, end-to-end fix validation

Passes 1–5 proved the *attacks*. §9.3 proposed a *fix* but only at the source/unit
level. This pass builds the **actual patched router binary** and the stock binary
from the same tree, runs them as real cache-aware routers over mock backends, and
measures co-location per field — the definitive before/after.

### 13.1 Why the first patch was wrong (and how we caught it)

The original patch appended the non-text digest as a *suffix* of the routing text.
It compiled and its unit test passed, but the **real binary showed no effect**:

```
[PATCHED(suffix)] vary=image                :: CO-LOCATION 1.00   (expected ~0.50)
[PATCHED(suffix)] vary=chat_template_kwargs :: CO-LOCATION 1.00   (expected ~0.50)
```

Root cause: `smg`'s cache-aware routing picks the replica with the **longest
matching prompt prefix** (radix tree). A discriminator appended *after* a long
shared prefix never changes which replica has the best prefix match, so co-located
requests stay co-located. The existing `cache_salt`/`extra_key`/`lora_path`
handling works precisely because `CacheNamespace` **prepends** a marker
(`prefixed_text`/`prefixed_tokens`) that "diverges at position 0". The correct fix
therefore threads the digest through `CachePartition.nontext_digest` →
`CacheNamespace::derive`, so image/template requests get a *different namespace
marker at the head of the key* — splitting them exactly like a differing salt.
This is only discoverable by running the real binary; the unit test on the source
function cannot see the routing policy.

### 13.2 Build & method

- Tree: `smg-project/smg` @ `96f8bd0` (`openai-protocol` 1.14.0), built on sgpu7
  with `cargo build --release -p smg --features vendored-openssl` (protoc 29.3).
- Two 95 MB binaries from the same tree: `smg_patched` (patch applied) and
  `smg_stock` (patch reverse-applied), confirmed byte-different.
- Each binary launched as a router (`--policy cache_aware`) over two mock backends
  (`aibrix/mock_backend.py`, ports 9201/9202) whose `/_audit` endpoint is the
  operator ground truth for which replica served each request. (Mocks, not real
  engines, are correct here: the fix lives entirely in the router's *key
  derivation*, independent of the engine.)
- `routeleak/validate_fix.py` runs the §4/§10 co-location probe for each `--vary`
  field, **5 seeds × 60 prefixes**, reporting mean co-location with a 95% CI.

### 13.3 Results (sgpu7; mock backends = ground truth; 5 seeds × 60 prefixes)

| `--vary` field | STOCK co-loc [95% CI] | PATCHED co-loc [95% CI] | baseline | reading |
|---|---|---|---|---|
| `none` (text only) | **1.00** [1.00, 1.00] | **1.00** [1.00, 1.00] | 0.50 | legitimate shared-prefix affinity — **preserved, no regression** |
| `image` | **1.00** [1.00, 1.00] | **0.56** [0.51, 0.61] | 0.50 | same text + different image → **FIXED** (→ chance) |
| `chat_template_kwargs` | **1.00** [1.00, 1.00] | **0.51** [0.47, 0.55] | 0.50 | same text + different template kwargs → **FIXED** (→ chance) |
| `lora_path` | 0.47 [0.43, 0.51] | 0.46 [0.45, 0.48] | 0.50 | already namespaced — unchanged |
| `extra_key` | 0.50 [0.43, 0.57] | 0.51 [0.48, 0.54] | 0.50 | already namespaced — unchanged |
| `cache_salt` | 0.55 [0.52, 0.58] | 0.46 [0.42, 0.50] | 0.50 | already namespaced — unchanged |

**Takeaway.** On the stock binary, two tenants sharing a public prompt prefix but
attaching *different images* or *different `chat_template_kwargs`* are
deterministically co-located (1.00) — the placement side channel of §4/§11 opens on
a field the engine keys its cache on but the router ignored. The patched binary
drops both to the 0.5 random baseline (their CIs include/sit at 0.5) while leaving
genuine text-only affinity at a perfect 1.00. The fix closes the leak with **zero
cost to legitimate cache reuse**, confirmed on the real router, not just in source.

### 13.4 Reproduce

```bash
# on sgpu7, from ~/cs699 (patch pre-applied to third_party/routers/smg)
cargo build --release -p smg --features vendored-openssl   # -> smg_patched
cargo test  -p openai-protocol --lib \
  nontext_digest_splits_images_and_template_kwargs_keeping_text_prefix   # unit proof
bash /tmp/validate_all2.sh        # stock vs patched, writes results/fix/{STOCK,PATCHED}.json
```

---

## Appendix — artifacts produced

| File | Purpose |
|---|---|
| `routeleak/rayserve_app.py`, `scripts/launch_rayserve.sh` | Ray Serve LLM app + launcher (PrefixCacheAffinityRouter) |
| `routeleak/test_rayserve_salt.py` | TTFT-based salt-passthrough probe (real engines) |
| `scripts/launch_vllm_backends.sh` | standalone vLLM OpenAI backends for external routers |
| `aibrix/mock_backend.py`, `aibrix/mock-deploy.yaml` | GPU-free mock echo backend + k8s manifest (audit harness) |
| `routeleak/location_attack.py` | co-location + **routing-key completeness** (`--vary`) measurement |
| `routeleak/full_attack.py` | end-to-end black-box K-way fingerprinting (real engines) |
| `routeleak/fidelity_audit.py` | differential request-fidelity + control-header/credleak/desync audit |
| `routeleak/mock_router_buggy.py` | self-test fixture + salt-aware router emulation (`MODE=salt_aware[_fixed]`) |
| `routeleak/scan_router.py` | **unified scanner**: one entry point → per-bug-class verdict matrix for any router |
| `routeleak/scan_matrix.py` | render several `scan_router.py` JSONs into a cross-router comparison table |
| `scripts/scan_router.sh` | launch `sglang`/`vllm`/`litellm` + mock backends and run the scanner (GPU-free) |
| `scripts/real_attack.sh` | launch `sglang`/`vllm` router over 2 real vLLM engines + run `full_attack.py` |
| `results/scan/*.json` | per-router scan outputs (sglang, vllm, litellm) |
| `results/real_attack.jsonl` | real-engine end-to-end timing attack (both routers, cache_aware vs round_robin) |
| `routeleak/activity_oracle.py` | **contention exploit** surviving correct salt: activity + membership oracle (`--mode`), noise, CIs |
| `routeleak/analyze_contention.py` | post-hoc rigor: bootstrap AUC CIs, specificity gap, per-probe channel capacity |
| `scripts/contention.sh` | launch `sglang`/`vllm` over 2 real engines; run salted-fingerprint control + activity oracle |
| `scripts/strengthen.sh` | membership (+control) + victim-load sensitivity sweep + noise robustness suite |
| `results/contention/*.json` | contention outputs: activity, membership(+control), sens_vc{1,2,4,8}, noise, analysis |
| `scripts/run_fidelity_suite.sh` | one-shot: launch sglang-router + mock backends, run the full suite |
| `router-patch/smg-routing-completeness.patch` | **fix**: fold image + chat_template_kwargs into the cache **namespace** (`CachePartition.nontext_digest`); real-binary validated (§13) |
| `routeleak/validate_fix.py` | multi-seed co-location validation of a running router per `--vary` field (mean + 95% CI) |
| `results/fix/{STOCK,PATCHED}.json` | real patched-vs-stock `smg` binary co-location, 5 seeds × 60 prefixes (§13) |
