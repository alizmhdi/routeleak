# A100 Reproduction: RQ2 and the Salt-Aware Defense on New Hardware

**Status:** ✅ Complete  
**Date:** 2026-11-11  
**Data:** `results/a100_mig2_qwen1.5b/` (`rq2_n2.jsonl`, `defense_leak_n2.jsonl`, `defense_eff_n2.jsonl`, run logs)  
**SGLang version:** 0.5.19 (Docker: `lmsysorg/sglang:v0.5.19-cu129`), sglang-router 0.3.2, salt-aware patch from `router-patch/`

## Purpose

Every earlier result came from one testbed (sgpu9, 2× L40S, Qwen2.5-0.5B, 4 replicas). Before building the black-box oracle ([proposal §10](proposal.md), gate 1), we re-ran the two results the proposal rests on, on different hardware with a larger model:

1. **RQ2:** with per-tenant salts, the engine isolates the KV cache but the router still co-locates tenants who send the same prefix.
2. **Defense:** the salt-aware router brings co-location to chance without losing cache efficiency.

Both reproduce.

## Setup

| | Original (RQ2 / defense docs) | This run |
|---|---|---|
| Host | sgpu9 | Chameleon CHI@TACC, liqid06 (bare metal, AMD EPYC 7763) |
| GPU | 2× L40S, replicas share GPUs | 1× A100-PCIe-40GB, **MIG 2× 3g.20gb** |
| Isolation between replicas | none (2 replicas per GPU) | hardware (one replica per MIG slice) |
| Model | Qwen2.5-0.5B-Instruct | **Qwen2.5-1.5B-Instruct** |
| Replicas | 4 (chance co-location 25%) | **2 (chance co-location 50%)** |
| Software | Docker `v0.5.19-cu129`, router 0.3.2 | same image, same router, same patch |
| Driver | — | 580, CUDA 12.9 in container |

One replica per MIG slice follows proposal §9: router leakage must not be confused with interference between processes on a shared GPU. MIG gives each replica its own SMs, L2 slice and memory controllers.

Method and trial counts are unchanged from [rq2-composition.md](rq2-composition.md) and [defense-salt-aware-router.md](defense-salt-aware-router.md): 100 randomized trials per condition, caches flushed between trials, operator-side probes for co-location. CIs are Wilson 95% for co-location and bootstrap 95% (1000 resamples) for AUC.

## Results

### RQ2: placement leaks with the engine salt on

| Condition | Attacker cache hits | Co-location | 95% CI | TTFT AUC [95% CI] † | pos / neg TTFT |
|---|---|---|---|---|---|
| `cache_aware`, no salt | 100% | — * | | **1.000** [1.00, 1.00] | 24.1 / 195.2 ms |
| `cache_aware` + salt | **0%** | **44/44** | [0.92, 1.00] | 0.417 [0.31, 0.52] | 195.5 / 195.3 ms |
| `round_robin` + salt | 0% | 0/45 | [0.00, 0.08] | 0.307 [0.21, 0.41] | 195.6 / 195.2 ms |

Original (4 replicas, L40S): `cache_aware` + salt co-located 51/51 [0.93, 1.00] with 0% hits; `round_robin` + salt 0/55.

\* Not measurable without salt: the operator probe of replica 0 caches the shared prefix there, so the attacker probe always "finds" it on replica 0. The original data shows the same artifact (attacker replica = 0 in 52/52 trials). AUC = 1.0 confirms reuse directly.  
† The salted AUCs in this table and the next were measured with a client-side timing confound, since fixed. See [Timing](#timing-a-harness-confound-and-a-residual-placement-signal). Co-location and cache hits are unaffected.

### Defense: stock vs salt-aware router

| Router | Endpoint | Salt | Attacker hits | Co-location | 95% CI | AUC [95% CI] † |
|---|---|---|---|---|---|---|
| Stock | completions | per tenant | 0% | **53/53** | [0.93, 1.00] | 0.595 [0.48, 0.72] |
| Stock | chat | per tenant | **100%** | — ‡ | | **1.000** [1.00, 1.00] |
| Stock | completions | none | 100% | — * | | 1.000 |
| **Salt-aware** | completions | per tenant | 0% | **30/55** | [0.42, 0.67] | 0.548 [0.44, 0.67] |
| **Salt-aware** | chat | per tenant | 0% | **26/47** | [0.41, 0.69] | 0.492 [0.39, 0.61] |
| Salt-aware | completions | none | 100% | — * | | 1.000 |

‡ The stock router strips `cache_salt` on chat, so the victim's entry is cached unsalted and the salted operator probe finds nothing.

- **Placement leak closed.** Salt-aware co-location is 56/102 = 0.55 pooled, consistent with the 0.50 chance level for 2 replicas. Original: 19/106 ≈ 0.18 against 0.25 chance.
- **Chat salt drop reproduced and fixed.** The stock router gives the attacker 100% cache hits on chat even with per-tenant salts. The patched router: 0%.
- **Intended sharing preserved.** Unsalted traffic keeps full cross-tenant reuse (AUC 1.0, 100% hits) through the patched router.

### Efficiency (RQ5 method, 10 tenants × 20 requests, every tenant salted)

| Router / policy | Hit rate | Avg TTFT | p95 TTFT | Original hit rate (4 replicas) |
|---|---|---|---|---|
| Stock `cache_aware` | 95.0% | 23.6 ms | 65.6 ms | 95.0% |
| **Salt-aware `cache_aware`** | **95.0%** | 23.3 ms | 65.7 ms | 95.0% |
| Stock `round_robin` | 90.0% | 25.6 ms | 66.1 ms | 80.0% |

The salt-aware router costs nothing in same-tenant cache efficiency. With the 1.5B model, a miss costs ~46 ms (20.5 ms hit vs ~67 ms miss median), so policy differences now show in TTFT, not only in hit rate. The defense doc's TTFT caveat (0.5B too quiet) no longer applies at this scale.

## What changed vs the original runs

- **Larger timing gap.** Hit vs miss TTFT for the RQ2 prefix is 24 vs 195 ms (was 18 vs 45 ms). The larger model and the smaller compute slice both lengthen prefill. This gives the black-box oracle more signal to work with.
- **Chance level is 50%, not 25%.** Co-location of 44/44 and 53/53 is still far above chance (lower CI bounds 0.92–0.93), but 2 replicas give a weaker efficiency comparison: `round_robin` loses only 5 points of hit rate, because each tenant's prefix is cached on both replicas after two requests.

## Timing: a harness confound, and a residual placement signal

**Data:** `rq2_repeat_n2.jsonl`, `rq2_direct_n2.jsonl` (old harness); `rq2_decoyfix_n2.jsonl`, `rq2_decoyfix_rep_n2.jsonl` (fixed harness). 100 trials per run, all salted, 2 replicas.

### The confound

With salted `round_robin`, the attacker always lands on the replica the victim did not use, so its TTFT should not depend on the victim. Yet it read AUC 0.307, 0.328 and 0.341 in three runs, with positives 0.3–0.5 ms slower. The effect stayed with the router bypassed (`--victim-url`: victim and attacker straight to different replicas, both directions: 0.400, 0.335), so the router was not the cause.

The cause was in `rq2_composition.py`. Negative trials generated their 1500-word decoy document right before the timed attacker probe; positive trials did not. That client-side work happened outside the timed window but still made negative probes faster. Commit `f44ea26` fixes it: the decoy is now drawn every trial, before the victim's request.

### Before and after the fix

| Condition | Harness | Runs | Per-run AUC | Pooled AUC, stratified by run [95% CI] |
|---|---|---|---|---|
| `round_robin` + salt | old | 3 (+2 router-bypassed) | 0.307, 0.328, 0.341 (bypassed: 0.400, 0.335) | — |
| `round_robin` + salt | **fixed** | 3 | 0.487, 0.456, 0.518 | 0.487 [0.42, 0.55] |
| `cache_aware` + salt | old | 3 | 0.417, 0.492, 0.496 | — |
| `cache_aware` + salt | **fixed** | 4 | 0.649, 0.569, 0.692, 0.569 | **0.620 [0.56, 0.67]** |

The pooled AUC compares positives and negatives only within each run, so baseline drift between runs does not inflate it. The CI is a bootstrap that resamples trials within each run.

### The residual signal

With the confound removed, `round_robin` returns to chance, but salted `cache_aware` shows a small, reproducible TTFT difference:

- All four runs are above 0.5. Median TTFT is 0.15–0.51 ms lower for positives.
- Attacker cache hits are 0% and co-location is 100% (200/200 positive trials). The engine never serves the attacker from the victim's KV cache.
- Under the old harness, the confound's ~0.4 ms penalty on positives roughly cancelled this signal. That is why salted `cache_aware` read 0.42–0.50 before.

So a request routed to the replica that just served the victim is slightly faster even without a cache hit. We have not identified the mechanism. Warm state on the recently active replica is the obvious candidate.

### The salt-aware router removes it

**Data:** `defense_leak_decoyfix_n2.jsonl`, `defense_leak_decoyfix2_n2.jsonl`. Fixed harness, salted, stock and patched routers interleaved in the same sessions.

| Router | Endpoint | Runs | Per-run AUC | Pooled AUC [95% CI] | Co-location | Attacker hits |
|---|---|---|---|---|---|---|
| Stock `cache_aware` | completions | 5 (4 above + 1 here) | 0.649, 0.569, 0.692, 0.569, 0.656 | **0.627 [0.58, 0.67]** | 255/255 | 0% |
| **Salt-aware `cache_aware`** | completions | 6 | 0.503, 0.582, 0.532, 0.508, 0.446, 0.444 | **0.502 [0.45, 0.55]** | 151/278 = 0.54 (chance 0.50) | 0% |
| Stock `cache_aware` | chat | 1 | 1.000 | — | — ‡ | **100%** |
| **Salt-aware `cache_aware`** | chat | 1 | 0.498 | — | 24/49 | 0% |

With the patch, the attacker's placement no longer depends on the victim's prefix, so the residual signal has nothing to track. The pooled AUC sits at chance, and its CI does not overlap the stock router's.

### Implications

- **Earlier salted AUCs need re-measuring.** Every salted AUC measured before `f44ea26` carries the confound: the two tables above, and the L40S results in [rq2-composition.md](rq2-composition.md) and [defense-salt-aware-router.md](defense-salt-aware-router.md). Their "AUC at chance" readings should not be cited until re-run. Co-location and cache-hit results are operator-side and unaffected.
- **This is a candidate signal for gate 1.** It tracks placement, needs no cross-tenant cache hit, and shows up in the attacker's own TTFT. It is also weak: one probe gives AUC 0.63, measured on a quiet system with 2 replicas. It is untested under background load (proposal §10, caveat 3).
- **The defense now covers it.** The salt-aware router brings co-location and the residual timing signal to chance at once, consistent with the proposal's view that namespace separation in the router is the primary fix.

## Caveats

- **Operator-side ground truth.** As before, co-location comes from operator probes. The residual timing signal above is the first attacker-side evidence, and it is preliminary.
- **Few repeats.** Only the salted `cache_aware` and `round_robin` conditions were repeated. The other conditions ran once.

## Testbed changes

The scripts now run on a single MIG-partitioned GPU as well as the original 2-GPU host:

- `scripts/launch.sh`: replica devices come from `GPUS` (space-separated; default `"0 1"`, the original layout). Memory fraction scales with replicas per device.
- `scripts/mig.sh up|list|down`: creates the MIG slices (default 2× 3g.20gb) and prints their UUIDs. On the Chameleon CUDA image the mode switch needs a GPU reset, which `nvidia-persistenced` and the unused `nvidia_drm`/`nvidia_modeset` modules block, so the script releases them first.
- `scripts/setup_node.sh`: Docker, NVIDIA container toolkit, the SGLang image, a client venv, the model, and CPU/GPU latency settings on a fresh node. Works around Chameleon's unreachable Ubuntu mirror.
- `scripts/build_router.sh`: raises the container's open-file limit. Cargo on a 256-core host exceeded Docker's default 1024.
- `run_rq2.sh`, `run_defense.sh`: now pass `--n-replicas` to `rq2_composition.py`. They previously relied on its default of 4.
- Experiment scripts read the model name from `$MODEL`, so requests match what `launch.sh` serves.

Reproduce:

```bash
MODEL=Qwen/Qwen2.5-1.5B-Instruct scripts/setup_node.sh
scripts/mig.sh up
export MODEL=Qwen/Qwen2.5-1.5B-Instruct GPUS="$(scripts/mig.sh list)"
ROUTER_SRC=$HOME/src/sglang-saltaware scripts/build_router.sh
scripts/run_rq2.sh 2 100
scripts/run_defense.sh 2 100
scripts/stop.sh && scripts/mig.sh down
```

---

## Next Step → Gate 1: Black-Box Replica Visibility

Both results the proposal builds on now hold on a second testbed. The open question is still whether an API-only attacker can observe placement without operator probes ([proposal §10](proposal.md), gate 1), but there is now a concrete starting point: the residual signal above. Next:

1. Characterize the residual signal: its dependence on the gap between victim and attacker requests, and on prompt length.
2. Run the load sweep from proposal §10 (caveat 3). Timing signals of this size are the ones most likely to collapse under background traffic.
3. Re-measure the L40S salted AUCs with the fixed harness, if that testbed is still available.
