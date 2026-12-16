# A100 Testbed Report — 2026-11-11

Results from the first day on the Chameleon A100: we moved the ReplicaScope testbed to new hardware, reproduced RQ2 and the salt-aware defense, found and fixed a timing confound in our own measurement script, and re-measured the defense with the fixed script.

Full write-up with method details: [`docs/a100-reproduction.md`](../../docs/a100-reproduction.md). Branch: `a100-reproduction`.

## Summary

| # | Result | Key numbers |
|---|---|---|
| 1 | **RQ2 reproduces.** With per-tenant salts the engine isolates the KV cache, but the stock router still places the attacker on the victim's replica. | 0% attacker cache hits; co-location 44/44 [0.92, 1.00], chance 0.50 |
| 2 | **The salt-aware defense reproduces.** Co-location drops to chance at no cache-efficiency cost, and the patch fixes the chat salt drop. | co-location 56/102; hit rate 95% vs 95%; chat attacker hits 100% → 0% |
| 3 | **Our timing harness had a confound.** Extra client-side work before negative probes made them ~0.4 ms faster and skewed every salted TTFT AUC. Fixed in `f44ea26`. | `round_robin` + salt: 0.31–0.41 before, 0.487 [0.42, 0.55] after |
| 4 | **With the fix, the stock router shows a small timing signal that tracks placement, and the salt-aware router removes it.** | stock 0.627 [0.58, 0.67] vs salt-aware 0.502 [0.45, 0.55], both 0% cache hits |

## Testbed

| | Original (sgpu9) | This run |
|---|---|---|
| Host | sgpu9 | Chameleon CHI@TACC, liqid06, bare metal (AMD EPYC 7763, 256 cores) |
| GPU | 2× L40S, replicas share GPUs | 1× A100-PCIe-40GB, MIG 2× 3g.20gb, one replica per slice |
| Model | Qwen2.5-0.5B-Instruct | Qwen2.5-1.5B-Instruct |
| Replicas | 4 (chance co-location 25%) | 2 (chance co-location 50%) |
| Software | `lmsysorg/sglang:v0.5.19-cu129`, sglang-router 0.3.2 | same image, same router, same salt-aware patch |

All runs: 100 randomized trials, caches flushed between trials, victim salt `tenant_victim`, attacker salt `tenant_attacker`. CIs are Wilson 95% for co-location and bootstrap 95% for AUC. Pooled AUCs are stratified by run (positives compared only with negatives from the same run).

## 1. RQ2: placement leaks with the engine salt on

Old harness; co-location and cache hits are unaffected by the confound.

| Condition | Attacker cache hits | Co-location [95% CI] | TTFT AUC * | pos / neg TTFT |
|---|---|---|---|---|
| `cache_aware`, no salt | 100% | — † | 1.000 | 24.1 / 195.2 ms |
| `cache_aware` + salt | **0%** | **44/44** [0.92, 1.00] | 0.417 | 195.5 / 195.3 ms |
| `round_robin` + salt | 0% | 0/45 [0.00, 0.08] | 0.307 | 195.6 / 195.2 ms |

\* Salted AUCs here carry the harness confound (section 3).  
† Not measurable without salt: the operator's own probe caches the prefix on the first replica it checks.

## 2. Defense: stock vs salt-aware router (first pass)

Old harness.

| Router | Endpoint | Salt | Attacker hits | Co-location [95% CI] |
|---|---|---|---|---|
| Stock | completions | per tenant | 0% | **53/53** [0.93, 1.00] |
| Stock | chat | per tenant | **100%** (salt dropped by router) | — |
| Salt-aware | completions | per tenant | 0% | **30/55** [0.42, 0.67] |
| Salt-aware | chat | per tenant | 0% | **26/47** [0.41, 0.69] |
| Salt-aware | completions | none | 100% (sharing preserved) | — |

**Efficiency** (10 tenants × 20 requests, all salted):

| Router / policy | Hit rate | Avg TTFT | p95 TTFT |
|---|---|---|---|
| Stock `cache_aware` | 95.0% | 23.6 ms | 65.6 ms |
| Salt-aware `cache_aware` | **95.0%** | 23.3 ms | 65.7 ms |
| Stock `round_robin` | 90.0% | 25.6 ms | 66.1 ms |

## 3. Timing confound in the harness

With salted `round_robin`, the attacker always lands on the replica the victim did not use, so its timing cannot depend on the victim. Yet:

| Run | Harness | AUC [95% CI] |
|---|---|---|
| `round_robin` + salt, 3 runs | old | 0.307, 0.328, 0.341 |
| Router bypassed, victim → R1, attacker → R2 | old | 0.400 [0.30, 0.52] |
| Router bypassed, victim → R2, attacker → R1 | old | 0.335 [0.23, 0.44] |
| `round_robin` + salt, 3 runs | **fixed** | 0.487, 0.456, 0.518 → pooled **0.487 [0.42, 0.55]** |

**Cause:** `rq2_composition.py` generated the 1500-word decoy document only in negative trials, right before the timed probe. The work fell outside the timed window but still sped up the next request. **Fix (`f44ea26`):** the decoy is drawn every trial, before the victim's request.

**Impact:** every salted TTFT AUC measured before the fix is confounded, including the L40S figures in `docs/rq2-composition.md` and `docs/defense-salt-aware-router.md` (now annotated), and the "timing AUC 0.477 (chance)" cited in `docs/proposal.md` §5 (not edited). Co-location and cache-hit results are unaffected.

## 4. Fixed harness: residual signal and defense

Salted, `/v1/completions` unless noted, stock and salt-aware runs interleaved.

| Router | Runs | Per-run AUC | Pooled AUC [95% CI] | Co-location | Attacker hits |
|---|---|---|---|---|---|
| Stock `cache_aware` | 5 | 0.649, 0.569, 0.692, 0.569, 0.656 | **0.627 [0.58, 0.67]** | 255/255 | 0% |
| Salt-aware `cache_aware` | 6 | 0.503, 0.582, 0.532, 0.508, 0.446, 0.444 | **0.502 [0.45, 0.55]** | 151/278 (chance 0.50) | 0% |
| Stock `cache_aware`, chat | 1 | 1.000 | — | — | **100%** |
| Salt-aware `cache_aware`, chat | 1 | 0.498 | — | 24/49 | 0% |

- With the stock router, an attacker request routed to the replica that just served the victim is 0.15–0.5 ms faster at the median, with no cross-tenant cache hit. The old harness's confound had roughly cancelled this out.
- The salt-aware router removes it together with co-location; the two pooled CIs do not overlap.
- Preliminary: quiet system, 2 replicas, mechanism not identified.

## Code and script changes (branch `a100-reproduction`)

| Commit | Change |
|---|---|
| `dfb77fd` | `launch.sh` takes replica devices from `GPUS`; new `mig.sh` and `setup_node.sh`; `build_router.sh` raises the container open-file limit; `run_rq2.sh`/`run_defense.sh` pass `--n-replicas`; scripts read `$MODEL` |
| `76fe4f5` | First A100 results and `docs/a100-reproduction.md` |
| `f44ea26` | Harness fix (decoy drawn every trial); `/flush_cache` retry; `--victim-url` option |
| `a1214c8`, `525765e`, `5ec3019` | Confound analysis, fixed-harness results, defense runs, doc updates |

## Data files

| File | Harness | Contents |
|---|---|---|
| `a100_smoke.jsonl` | old | Bring-up check, 10 trials salted / unsalted |
| `rq2_n2.jsonl` | old | RQ2: `cache_aware` no salt, `cache_aware` + salt, `round_robin` + salt |
| `defense_leak_n2.jsonl` | old | Defense: stock / salt-aware × completions / chat / unsalted |
| `defense_eff_n2.jsonl` | n/a | Efficiency: stock `cache_aware`, salt-aware `cache_aware`, stock `round_robin` |
| `rq2_repeat_n2.jsonl` | old | Salted `round_robin` and `cache_aware`, 2 repeats each |
| `rq2_direct_n2.jsonl` | old | Router bypassed (both directions) + `round_robin` baseline |
| `rq2_decoyfix_n2.jsonl` | fixed | Salted `round_robin` ×2, `cache_aware` ×1 |
| `rq2_decoyfix_rep_n2.jsonl` | fixed | Salted `cache_aware` ×3, `round_robin` ×1 |
| `defense_leak_decoyfix_n2.jsonl` | fixed | Salt-aware ×3, stock ×1 (completions) |
| `defense_leak_decoyfix2_n2.jsonl` | fixed | Salt-aware completions ×3; chat salt-aware ×1, stock ×1 |
| `*_run.log`, `run.log` | | Console output of each session |

Each JSONL row is one trial: `tag`, `positive`, `ttft` (seconds), `cached_tokens`, `victim_replica`, `attacker_replica`, `colocated`, `seed`.

## Reproduce

On a fresh Chameleon `CC-Ubuntu22.04-CUDA` node:

```bash
MODEL=Qwen/Qwen2.5-1.5B-Instruct scripts/setup_node.sh
scripts/mig.sh up
export MODEL=Qwen/Qwen2.5-1.5B-Instruct GPUS="$(scripts/mig.sh list)"
ROUTER_SRC=$HOME/src/sglang-saltaware scripts/build_router.sh
scripts/run_rq2.sh 2 100
scripts/run_defense.sh 2 100
scripts/stop.sh && scripts/mig.sh down
```

## Open items

- Re-measure the L40S salted AUCs with the fixed harness, and update the figure cited in `docs/proposal.md` §5.
- Repeat with more replicas (smaller MIG slices) for a stronger efficiency comparison.
- Push `a100-reproduction` and open a PR.
- The A100 lease ends **Mon 2026-11-17, 9:50 am PST**; all results so far are copied here.
