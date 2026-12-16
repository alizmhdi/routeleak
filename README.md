# ReplicaScope

ReplicaScope evaluates tenant isolation in cache-aware LLM serving. A tenant's cache salt can isolate its cached state at the engine while requests from different tenants still share a replica. The routing patches scope affinity by cache namespace to reduce this source of timing leakage.

## Saved results

The main timing study used two vLLM 0.11.0 engines serving Qwen2.5-1.5B-Instruct on two NVIDIA L40S GPUs with a CUDA 12.8 driver. Each timing row uses three independent runs on `/v1/completions` with distinct tenant salts. Placement was measured separately on recording backends or with operator-side placement measurements.

| Router | Affinity key | Chat salt | Salt-only co-location | Cache-hit identification | Activity Δ AUC | Prefix identification |
|---|---|---|---:|---:|---:|---:|
| SGLang router 0.3.2 | Text | Dropped | 1.00 | 9% | +0.22 | 100% |
| AIBrix 0.8.0 | Text | Preserved | 1.00 | 8% | +0.32 | 27% |
| Ray Serve 2.52 | Text | Preserved | 1.00 | 13% | +0.33 | 45% |
| vLLM router 0.1.17 | Salt scoped | Preserved | Skewed¹ | 3% | +0.03 | 11% |
| SMG `96f8bd0` | Salt scoped | Preserved² | 0.55 | 8% | +0.02 | 4% |
| SGLang router 0.3.2 with the namespace-first patch | Salt scoped | Preserved | 0.48 | — | +0.05 | 12% |

Co-location is the fraction of request pairs that share a replica. Independent uniform placement across two replicas gives 0.50. Chance identification is 1 in 12 for the cache-hit test and 1 in 10 for the prefix test. Activity Δ AUC is the shared-prefix AUC minus the fresh-prefix AUC, averaged across runs.

¹ Most vLLM-router requests in this placement run landed on one replica. Its salt-scoped affinity key was confirmed in source. ² The SMG chat salt check used release 1.15.0.

Both SGLang builds preserved salt on `/v1/completions`. With matched settings on that endpoint, the patch reduced co-location from 1.00 to 0.48 and prefix identification from 100% to 12%. The SMG patch extends the existing namespace to image content and chat-template parameters. Their co-location rates fell from 1.00 to 0.56 and 0.51 in the original runs and to 0.49 and 0.47 in the replication.

| Path | Contents |
|---|---|
| [results/timing](results/timing/) | Five-router timing battery, controls, run logs, and cancellation checks |
| [results/review_ablation](results/review_ablation/) and [results/review_ray](results/review_ray/) | Matched SGLang ablation, workload variants, binary checksums, and Ray follow-up |
| [results/affinity](results/affinity/) | Final GPU-free placement measurements for SGLang, AIBrix, and Ray Serve |
| [results/fix](results/fix/) and [results/fix_v2](results/fix_v2/) | Original and replicated SMG repair measurements |
| [results/fidelity](results/fidelity/), [results/fidelity_sgpu7](results/fidelity_sgpu7/), and [results/scan](results/scan/) | Saved field-preservation and router audit results |
| [results/a100_mig2_qwen1.5b](results/a100_mig2_qwen1.5b/) | Earlier A100 MIG measurements and logs |
| [results/contention](results/contention/) and [results/legacy](results/legacy/) | Earlier single-system measurements and controls |
| [results/timing_invalid](results/timing_invalid/) and [results/affinity_superseded](results/affinity_superseded/) | Discarded or superseded runs. Cancellation delays affected the invalid AIBrix timing runs. Prefix reuse, probe order, and a stale router process affected the early placement runs. |
| [routeleak](routeleak/), [scripts](scripts/), [aibrix](aibrix/) | Experiment harness: timing and identification oracles, placement audit, field-fidelity audit, recording backends, launch and run scripts |
| [docs](docs/) | Per-question write-ups, the cross-router audit, the upstream disclosure texts in `docs/disclosure/`, and `EVIDENCE.md`, the claim-to-evidence ledger |
| [legacy](legacy/) | Older variants kept for provenance: A100-MIG versions of earlier harness files (`legacy/a100-variants/`) and the earlier `build_router_host.sh` (`legacy/router-fidelity-variants/`) |
| [results/patches](results/patches/) and [results/inputs](results/inputs/) | Three mitigation patches and the CC0 public role-prompt snapshot from `fka/awesome-chatgpt-prompts` at `f53d9af` |

## Reproduce figures and statistics

From the repository root, use Python 3.11 or newer.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install 'matplotlib==3.10.8' 'numpy==2.4.2'
python scripts/make_figures.py
```

The script reads committed measurements and writes figure PDFs and PNGs, LaTeX table rows, and `statistics.json` with input hashes under `results/generated/`. It runs offline. A fresh clone of this branch regenerates `statistics.json` and the Table II rows with no differences from the paper's.

The exact tests for the SGLang same-router ablation (success counts, Wilson and Clopper-Pearson intervals, exact McNemar, Fisher, and the one-sided binomial test against 10% guessing) need only the standard library:

```sh
python3 scripts/ablation_stats.py
```

## Re-run the experiments

The live experiments need the original testbed: two NVIDIA L40S GPUs, vLLM 0.11.0 with Qwen2.5-1.5B-Instruct on ports 8001 and 8002, a `.venv` holding each router, and for AIBrix a kind cluster. The runners write into `results/`.

| Experiment | Runner |
|---|---|
| Five-router timing battery (Table II) | `scripts/run_timing_battery.sh`, per host `scripts/run_battery_sgpu7.sh` and `run_battery_sgpu8.sh` |
| SGLang same-router ablation, fixed salt, full generations | `scripts/run_review_ablation.sh` (needs the build below) |
| Placement audit on recording backends | `scripts/run_affinity.sh`, `run_affinity_all.sh`, `run_affinity_sglang.sh` |
| SMG repair and its replication | `scripts/run_fix_replication.sh` |
| Field-fidelity audit | `scripts/run_fidelity_suite.sh` |
| Ray Serve and AIBrix follow-ups | `scripts/run_review_ray.sh`, `run_ray_followup.sh`, `run_aibrix_nodeport.sh` |

The oracles are `routeleak/activity_oracle.py` (activity and identification), `routeleak/validate_fix.py` (placement) and `routeleak/fidelity_audit.py`. Documents written before this consolidation refer to `router-patch/`, `data/` and `paper/`. They are now `results/patches/`, `results/inputs/` and `docs/EVIDENCE.md` plus `results/generated/`. The manuscript sources are not part of this repository.

## Build the mitigations

- **SGLang router 0.3.2.** On Linux x86-64, install the stock `sglang-router==0.3.2` wheel in `.venv`, and install the Rust toolchain, `curl`, and standard build tools. Run `scripts/build_router_host.sh` from the repository root. It applies the gateway and OpenAI protocol patches to the SGLang v0.5.19 source and the pinned protocol crate, runs the cache-namespace unit tests, and writes the patched Python package under `build/sglang_router_scoped/`.
- **SMG.** Apply `results/patches/smg-routing-completeness.patch` from the root of a fresh SMG checkout at `96f8bd0eb6901160f7d5d97c6f0db8ecc6679fb4`. Run `cargo test -p openai-protocol nontext_digest_splits` and `cargo test -p smg --lib nontext_digest_splits`. Build with `cargo build -p smg --release --bin smg`.
- **Salt forwarding.** Run `python -m pip install httpx` and `python routeleak/salt_forwarding_check.py --help` for the operator-side chat and completions smoke check. The standard-library recording backend in `aibrix/mock_backend.py` is for an isolated test environment.
