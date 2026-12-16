# Evidence and editorial decisions

The original paper rewrite was a writing/analysis change. Later additions that ran
new (GPU-free) experiments are listed in section 14; no earlier result file was modified.
The pre-rewrite manuscript, bibliography, plotting script, and figures are retained
in `archive/pre-acm-rewrite/`.

## Claim-to-artifact map

| Paper claim / figure | Owning evidence | Granularity / qualification |
|---|---|---|
| Unsalted identification, K=12, 60 trials | `results/real_attack.jsonl`; `scripts/real_attack.sh`; `routeleak/full_attack.py` | Four summary records; no request-level timings retained here. Counts are recovered from trial count × reported accuracy. |
| Salted identification, K=12, 40 trials | `results/contention/*_salted_fingerprint.json`; `scripts/contention.sh` | Summary-only controls. 2/40, 1/40, 4/40, 3/40 in SGLang CA/RR, vLLM CA/RR order. |
| Activity AUC and latency ECDF | `results/contention/*_activity.json` | Per-round shared/fresh timings and labels. Raw AUCs and medians checked against summaries. |
| Prefix-selectivity difference | Same activity files; `paper/make_figures.py` | Recomputed from unrounded AUCs; 3,000 paired-row bootstrap draws. SGLang CA: +0.458 [0.312, 0.608]. vLLM CA: +0.106 [-0.066, 0.277]. |
| K=10 contention identification | `results/contention/*_membership.json` | 40 trial records per router, including correctness, victim timing, other-candidate median, and rank. Full candidate vectors not retained. |
| Prime-only controls | `results/contention/*_membership_control.json` | 2/40 SGLang; 4/40 vLLM. |
| Concurrency sweep | `results/contention/*_sens_vc{1,2,4,8}.json` | 30 raw rounds per setting; AUCs/CIs recomputed. One worker repeatedly issues requests. |
| Background traffic | `results/contention/*_noise.json` | 40 raw rounds per router, four additional continuously issuing workers. Fresh-probe AUCs are reported, not hidden. |
| Communication experiment | `results/contention/sglang_cache_aware_covert.json`; `routeleak/activity_oracle.py::run_covert` | Summary only: 60 bits, zero errors, 62.4 s, 0.962 bit/s excluding calibration. No per-bit trace, no capacity claim, no constant-length-slot claim. |
| Routing-key repair | `results/fix/{STOCK,PATCHED}.json`; `routeleak/validate_fix.py`; `router-patch/smg-routing-completeness.patch` | Real router binaries, recording backends, five seeds × 60 prefixes. The active paper reanalyzes uncertainty from seed rates. |
| Backend engine/model/launch settings | `docs/cross-router-audit.md` §§1,11–13; `scripts/launch_vllm_backends.sh` | Recorded environment, not a fresh dependency inventory or rebuilt GPU run. |

## Corrections to the former manuscript

1. **K=20, 150 trials was not used.** Those figures appear in narrative notes and
   the previous paper, but `results/real_attack.jsonl` contains K=12, 60 trials.
   The new paper uses the machine-readable evidence.
2. **Router salt awareness is separated from engine salt enforcement.** The
   headline contention experiment uses salt-blind routing with salts preserved at
   the completion endpoint. It does not establish the same targeting attack on a
   correctly tenant-namespaced router.
3. **No universal four-router exploit claim.** Quantitative inference comparisons
   cover SGLang router 0.3.2 and vLLM router 0.1.17. SMG is a separate real-binary
   placement study over recording backends. Exploratory Ray/AIBrix notes are not
   promoted to equivalent controlled timing results.
4. **A public prefix does not identify one tenant.** The paper says workload-class
   or prefix-conditioned traffic analysis. Unique tenant attribution needs extra
   deployment knowledge or an exclusive prefix.
5. **The first event is not necessarily the first token.** `ttft()` returns at the
   first nonterminal `data:` event, without parsing generated content. The new
   axis labels and methods say time to first stream event.
6. **Victim streams close early.** The same timing function is used by victim and
   noise workers. Specifying `max_tokens=128` does not establish completed
   128-token generation. The paper describes repeated streaming-request load.
7. **Fresh-prefix probes are policy-dependent controls.** They are not assumed to
   always use another replica. An AUC difference is descriptive prefix selectivity,
   not a causal estimate of GPU contention or proof that a control is blind.
8. **No population perfection or channel-capacity claim.** Wilson intervals show
   finite-sample uncertainty for 40/40 identification. Degenerate bootstrap AUC
   intervals are explained. In-sample best-threshold accuracy is not used as a
   Shannon-capacity estimate. Communication is a bounded supplementary result.
9. **Fix uncertainty was reanalyzed.** Original JSON intervals used
   `1.96 * population_stdev / sqrt(5)`. The plot and paper now use
   `t(4,0.975) * sample_stdev / sqrt(5)` from the five rounded seed rates.
   Patched image: mean 0.557, t interval [0.477,0.636]; template: mean 0.510,
   [0.447,0.573]. Results remove deterministic affinity but do not prove exact
   independent placement. Raw JSONs and their original intervals are untouched.
10. **The image/template fix is not a cross-salt attack test.** Those conditions
    deliberately share `tenant_shared` as a salt and vary one other field. Image
    payloads are sentinel bytes over mocks, not validated vision inputs.
11. **No zero-cost or exhaustive-defense conclusion.** Identical-request affinity
    is retained, but throughput, cache-hit ratio, patched contention, scheduler
    isolation, and all possible defenses are not measured. Replica partitioning
    is one potential defense, not proven necessary.
12. **Namespace hashing is not authentication.** The extension's non-text digest
    uses a 64-bit standard-library hasher; it is not a security proof. Proper
    namespace binding and collision/forgery resistance require separate analysis.

## Bibliography checks

Primary pages checked on 2026-11-15. The new bibliography corrects the author
lists for PROMPTPEEK and the ICML prompt-caching audit, fixes several paper titles,
and removes unneeded entries with incomplete or unverified metadata.

- PROMPTPEEK: https://www.ndss-symposium.org/ndss-paper/i-know-what-you-asked-prompt-leakage-via-kv-cache-sharing-in-multi-tenant-llm-serving/
- ICML audit: https://proceedings.mlr.press/v267/gu25b.html
- EarlyBird: https://arxiv.org/abs/2409.20002
- InputSnatch: https://arxiv.org/abs/2411.18191
- SafeKV: https://arxiv.org/abs/2508.08438
- KVGov: https://arxiv.org/abs/2608.09225
- KeyPooling: https://arxiv.org/abs/2608.17485
- Contention reliability: https://arxiv.org/abs/2609.06853
- Cloud co-residence: https://rist.tech.cornell.edu/papers/cloudsec.pdf
- vLLM cache design: https://docs.vllm.ai/en/stable/design/prefix_caching/
- SMG namespace routing: https://github.com/smg-project/smg/pull/2435
- SGLang: https://github.com/sgl-project/sglang
- vLLM production stack: https://github.com/vllm-project/production-stack
- Ray prefix routing: https://docs.ray.io/en/latest/serve/llm/user-guides/prefix-aware-routing.html
- Official ACM template: https://www.overleaf.com/latex/templates/acm-conference-proceedings-primary-article-template/wbvnghjbzwpc

The related-work prose makes scoped comparisons. It does not claim an exhaustive
novelty search or infer that another defense was evaluated in this project.


## Reference expansion and front matter

Keywords and CCS Concepts were removed at the author's request. Ten additional
references are cited in context, bringing the bibliography to 24 entries. The
added material documents serving mechanisms and the model used in evaluation;
it makes no new experimental or vulnerability claims about these systems.

Additional primary sources checked on 2026-11-15:

- PagedAttention (SOSP 2023): https://arxiv.org/abs/2309.06180
- SGLang / RadixAttention (NeurIPS 2024): https://proceedings.neurips.cc/paper_files/paper/2024/hash/724be4472168f31ba1c9ac630f15dec8-Abstract-Conference.html
- Orca (OSDI 2022): https://www.usenix.org/conference/osdi22/presentation/yu
- Sarathi-Serve (OSDI 2024): https://www.usenix.org/conference/osdi24/presentation/agrawal
- DistServe (OSDI 2024): https://www.usenix.org/conference/osdi24/presentation/zhong-yinmin
- Preble (ICLR 2025): https://proceedings.iclr.cc/paper_files/paper/2025/hash/5bc342f48de8264779952fac378f96dc-Abstract-Conference.html
- Mooncake (FAST 2025): https://www.usenix.org/conference/fast25/presentation/qin
- Parrot (OSDI 2024): https://www.usenix.org/conference/osdi24/presentation/lin-chaofan
- Fairness / Virtual Token Counter (OSDI 2024): https://www.usenix.org/conference/osdi24/presentation/sheng
- Qwen2.5 report: https://arxiv.org/abs/2412.15115

Preble's venue follows the official ICLR proceedings, rather than an inconsistent
venue label in an author blog. Published conference versions are used where
available; the Qwen report is cited as a preprint.

## STALA 2027 revision (2026-11-22)

Target: STALA 2027 (NDSS co-located; full papers at most 8 pages excluding
references/appendices; double-blind; NDSS IEEEtran template). The STALA build
is `stala/main.tex`; the pre-revision text, figures, and script are kept in
`archive/pre-stala-polish/`. No experiment was rerun and no result file changed in that revision (later additions: section 14).

### Figure-to-artifact map (current)

| Figure | Kind | Owning evidence |
|---|---|---|
| Fig. 1 left `figures/fig-motivation.tex` | TikZ schematic | Threat model (Sec. III); no data |
| Fig. 1 right `fig_teaser_trace` | Raw per-round SHARED/FRESH latencies, true round order | `results/contention/sglang_cache_aware_activity.json` (script asserts min active > max idle) |
| Fig. 2 `figures/fig-pipeline.tex` | TikZ pipeline | Design (Sec. IV) |
| Fig. 3 `figures/fig-keyorder.tex` | TikZ radix-tree illustration | Design (Sec. IV-C); the suffix-key failure is the one described in the text |
| Fig. 4 `fig_ident5` | Per-trial victim-minus-others latency, K=10, three runs pooled, six configurations | `results/timing/{sglang_cache_aware,ray_prefix,aibrix_prefix-cache,vllm_cache_aware,smg_cache_aware}_membership_s{1,2,3}.json`, `results/review_ablation/scoped_membership_s*.json` (see 16) |
| Fig. 5 `fig_affinity` | Cross-router placement audit: prefix-affine policy vs. non-affine control, per-seed ticks, t intervals (df=4) | `results/affinity/{sglang,aibrix,ray}_*_{chat,completions}.json` (see 14) |
| Fig. 6 `fig_fix` | Stock/patched SMG co-location, per-seed ticks, t intervals (df=4) | `results/fix/{STOCK,PATCHED}.json`; replication `results/fix_v2/` (see 14) |
| Table I | Summary per router and property; Delta and ID columns = three-run means / pooled accuracy from Table II; salt-first row from the ablation | as above; router sources (see 13); field preservation and AIBrix/Ray rows (see 14); timing (see 16) |
| Table II `generated/timing_rows.tex` | Five-router timing battery + SGLang variants, three runs each | `results/timing/`, `results/review_ablation/` (see 16) |

Superseded (2026-11-23, still generated, not in the paper): `fig_identification`,
`fig_activity`, `fig_sensitivity` (single runs in `results/contention/`), replaced by
the three-run battery (section 16).

Plot conventions: final printed size (column 250 pt, text 513 pt), Arial 6-7.5 pt,
CVD-validated palette (orange = leakage signal, blue = isolation mechanism,
gray = control), and a redundant marker/hatch/line-style encoding so every
figure survives black-and-white printing.

### Correction 13: vLLM router 0.1.17 is salt-scoped, not salt-blind

The earlier text said "the main contention experiments use salt-blind routers"
(plural). Source check at the `v0.1.17` tag of `third_party/routers/vllm-router`:
`src/routers/http/router.rs:1504` reads `(lora_name, cache_salt)` from the
request, and `src/policies/cache_aware.rs:281-284` prefixes the cache-aware
prefix-index key with a SHA-256 digest of that identity. Only SGLang router
0.3.2 is salt-blind among the timed routers. The paper now states this and
treats vLLM's weak selectivity (delta 0.106, CI includes 0; 6/40) as
*consistent with* salt-scoped affinity, explicitly not a controlled ablation,
because the routers differ in other policy details.

### 14. Cross-router placement audit (2026-11-23)

This section *does* add new experiments (GPU-free). New result files only; no
earlier result file was modified.

**What ran.** Each router in front of two recording backends (`aibrix/mock_backend.py`,
150 ms simulated service, `/_audit` log of worker, path, salt, text SHA-1,
`chat_template_kwargs`). Per field: 5 seeds x 60 fresh prefix pairs, probes in
shuffled order (`validate_fix.py --fresh-per-field --shuffle-probes`). Salt varies
on `/v1/completions`; image and template vary on chat under a common salt.

| Router | Prefix-affine / control | Launcher | How it ran |
|---|---|---|---|
| sglang-router 0.3.2 | `cache_aware` / `round_robin` | `scripts/run_affinity_sglang.sh` (sgpu8) | `.venv-sglrouter`, fresh router per policy; script refuses busy ports and checks it owns 9203 |
| AIBrix 0.8.0 | `routing-strategy: prefix-cache` / `random` | `scripts/run_affinity.sh` (sgpu8) | Gateway in a kind cluster (`docs/cross-router-audit.md`) |
| Ray Serve 2.52 | `PrefixCacheAffinityRouter` / default (power of two) | `scripts/run_affinity.sh` + `routeleak/rayserve_mock_app.py` | Real `build_openai_app` -> ingress -> LLMServer -> router; only the engine is replaced, via `RAYLLM_VLLM_ENGINE_CLS=rayserve_recording_engine.RecordingEngine` (`routeleak/rayserve_recording_engine.py`). CPU-only bundles (`GPU: 0` must be explicit; `BundleConfig` defaults to 1) |

**Results** (`generated/statistics.json` keys `affinity`, `fix_replication`,
`ray_fallback_diag`; all recomputed by `make_figures.py`):

- Prefix-affine policies: C = 1.000 in every seed for salt (completions), image,
  and template on all three routers. Empirical chance 0.500-0.522.
- Controls: mean C 0.460-0.553 across all fields and endpoints.
- Ray exception: `ray_prefix_completions.json` field `none`, third of five seeds = 0.433 with
  all 60 probes on one replica; `ray_diag_nosettle.json` field `salt`, ninth of ten seeds =
  0.483, same pattern. 2 of 50 no-pause Ray measurements (20 chat + 10
  completions + 20 diagnostic). `ray_diag_settle15.json` (15 s pause after the
  victim phase): 0 of 20. Interpreted as the router's documented load-imbalance
  fallback (`imbalanced_threshold=10` -> power of two); the paper says the
  pause difference is not conclusive.
- Salt forwarding on Ray: `results/fidelity/rayserve_salt.json` (kept on chat and
  completions). Other Table I field-preservation cells: `results/fidelity/{sglang,vllm_router,aibrix,smg}.json`.
  SGLang chat-salt drop matches upstream issue 48793 (`sglang_salt_issue`).
- Probe-order check: `results/affinity/sglang_round_order_check_{ordered,shuffled}.json`
  (3 seeds each, round-robin, completions, `none`): ordered 0.667/0.867/0.867,
  shuffled 0.567/0.567/0.467. Paper: "0.67-0.87".
- SMG replication under this protocol: `results/fix_v2/{STOCK,PATCHED}.json`
  (sgpu7, `scripts/run_fix_replication.sh`, same binaries as `results/fix/`).
  Stock image/template 1.000; patched 0.487 [0.395, 0.579] and 0.467
  [0.418, 0.515]; identical-request 1.000 in both. Fig. 8 and Table I still use
  the original `results/fix/` study; the replication is reported in the text.
- vLLM router: not measured on recording backends (it sent most victims in a run to
  one worker, which leaves C uninformative); Table I marks it salt-scoped from source.
- Ray 2.60.0 (latest at the time): `prefix_aware_router.py` still builds the key from
  `messages`/`prompt` text only (checked in the wheel; not run).

**Discarded runs** (kept in `results/affinity_superseded/`, README there; do not cite):

1. Prefix reuse across fields plus a pilot's persistent Ray prefix tree dragged
   Ray seed 0 down in every field -> rule: fresh prefixes per (field, seed).
2. Probes replayed in victim order let SGLang's round-robin counter align the
   sequences -> rule: shuffle probe order.
3. An orphaned cache-aware SGLang router (the launcher renames itself
   `sglang::router`, so `pkill -f sglang_router.launch_router` missed it) held port
   9203; later launches failed to bind their metrics port and died, so a
   "round-robin" run measured cache-aware routing (C = 1.00). The launcher now
   refuses busy ports and verifies port ownership by PID.

**Bibliography.** `vllm_router` now points to `vllm-project/router` (release
v0.1.17), not the production stack; added `aibrix` (v0.8.0) and
`sglang_salt_issue`.

**Not done.** No timing (contention) experiment on AIBrix or Ray Serve; Table I
marks their observable-isolation cells "---". Salt-blind routing in AIBrix and
Ray Serve has not been reported upstream.

### 15. Presentation rules (2026-11-23, author request)

- Router/engine versions, model names, and sample sizes appear only in the
  evaluation (setup paragraphs, Table I, and evaluation figures). Abstract,
  introduction, background, design, and Fig. 2 describe the framework generically.
- Sample sizes are stated once, in "Workloads and sample sizes" (Sec. V-A); results
  are reported as percentages (Table I, Fig. 4 labels, text). Raw counts remain in
  `generated/statistics.json` (`cache_content`, `membership`) and the result files;
  e.g. 100% = 40/40, 15% = 6/40, 5% = 2/40, 2.5% = 1/40, 7.5% = 3/40, 60% = 36/60,
  55% = 33/60; Ray fallbacks 4% = 2/50 without a pause, 0/20 with one.

### 16. Review follow-ups: same-router ablation and five-router timing (2026-11-23)

Prompted by an external review (single seeds; SGLang-vs-vLLM comparison not
controlled; three of five routers untimed; synthetic prompts; first-event timing;
fresh attacker salts). Everything below is new data; no earlier result file changed.

**Same-router ablation** (`results/review_ablation/`, `scripts/run_review_ablation.sh`,
sgpu7). `sglang-router` 0.3.2 stock wheel vs. a rebuild of the same 0.3.2 source
(SGLang tag v0.5.19 `sgl-model-gateway`, `bindings/python/pyproject.toml` version
0.3.2) with `router-patch/{sgl-model-gateway,openai-protocol}.patch`, built on the
host by `scripts/build_router_host.sh` (vendored OpenSSL, protoc 28.3; 5
`cache_namespace` unit tests pass); core hashes in `router_cores.sha256`. On
`/v1/completions` the namespace-first key is the only routing change. Variants, seeds
1-3, interleaved: `stock`, `scoped`, `fixedsalt` (`--attacker-salt
attacker-tenant-fixed`), `complete` (`--complete`). Placement of both builds on
recording backends: `placement_{stock,scoped}.json` (salt C 1.00 vs 0.48, identical
1.00 both); `salt_forwarding_{stock,scoped}.json` (scoped keeps the salt on chat).

**Five-router battery** (`results/timing/`, `scripts/run_timing_battery.sh`, drivers
`run_battery_sgpu7.sh` (SGLang, vLLM router), `run_battery_sgpu8.sh` (Ray Serve,
AIBrix, SMG), `run_ray_followup.sh`, `run_aibrix_nodeport.sh`). Two vLLM 0.11.0
engines, Qwen2.5-1.5B-Instruct, one L40S each, `--gpu-memory-utilization 0.6`; both
hosts have 2x L40S. File names: `{router}_{policy}_{experiment}_s{seed}.json`.
SGLang cache-aware activity/membership = copies of the ablation `stock_*` runs; Ray
activity/membership = copies of `results/review_ray/` (same harness and settings).
SMG = `smg_stock` binary (commit 96f8bd0 build, sha256 85ca1605...; `--version`
prints 1.11.0), copied from sgpu7 to sgpu8. AIBrix: `aibrix/qwen-forward-deploy.yaml`
(two pods running `aibrix/tcp_forward.py`, each piping to one host engine at
172.18.0.1:800x) behind the AIBrix 0.8.0 gateway; routing strategy chosen per request
with the `routing-strategy` header (`--header`). Real-prompt candidates:
`data/role_prompts.json` (sha256 c3037f31...), 1,691 prompts filtered from
`fka/awesome-chatgpt-prompts` @ f53d9aff (CC0): type TEXT, 80-600 words, exact
duplicates removed; 37% begin with "Act as" or "I want you to act as".

**Cancellation check and the discarded AIBrix pass.** Victims close each stream at its
first event, so the stack must cancel closed requests. `routeleak/cancel_check.py`
opens 16 streams (1,024 tokens, ignore_eos), closes them at the first event, and reads
`vllm:num_requests_running`: 0 on both engines 0.2 s later directly and through SGLang,
the vLLM router, and SMG (`results/timing/cancel_check/sgpu7_direct_sglang_vllm_smg.txt`)
and through AIBrix's envoy NodePort (172.18.0.2:32675), but 16 still running 0.2 s
later through `kubectl port-forward` :8888 (`.../sgpu8_aibrix_paths.txt`). The first
AIBrix pass used the port-forward; its activity rows show 34-46 running requests per
engine (vs <= 9 for the other routers) and both probes slowed alike. It is kept in
`results/timing_invalid/aibrix_portforward/` and not reported; the AIBrix rows come
from the NodePort rerun.

**Analysis.** `make_figures.py` section "End-to-end timing behind all five routers"
-> `generated/timing_rows.tex` (Table II) and `statistics.json` key `timing`
(per-run AUCs, bootstrap CIs, shifts = active minus idle median per probe, pooled
Wilson accuracies, and `victim_split`: identification trials with >= 2 running
requests on both engines at probe time, operator-side only). New figure
`fig_ident5` (Fig. 4): per-trial victim-minus-others latency, three runs pooled,
x-axis clipped to [-70, 135] ms (one Ray trial at +250 ms). Percentages round halves
up (`pct0`). Figures `fig_identification`, `fig_activity`, `fig_sensitivity` (single
runs from `results/contention/`) are still generated but no longer in the paper;
Fig. 1 right still shows the original SGLang run (Delta +0.46).

**Other notes.** (a) sgpu7 engines died at 11:12 during the first ablation pass (no
stack trace; GPU memory went to 0); the stalled run was killed, engines restarted with
the same settings, and the ablation rerun (`logs/run_review_ablation.engines-died.log`
on sgpu7). (b) The paper previously stated `--gpu-memory-utilization 0.45`; the 14 Nov
engine logs show 0.6 and the 12 Nov runs did not record it, so the value was removed
from the text. All new runs use 0.6. (c) An earlier single Ray Serve salted cache-hit
run gave 10/40 (`results/review_ray/prefix_salted_fingerprint.json`); the battery's
three runs give 15/120. Both are reported. (d) The vLLM router's real-prompt
identification (22/120, Wilson 12-26%) slightly exceeds guessing; unexplained, stated
as such.

**AIBrix NodePort rerun and Ray Serve check (completed 14:05).** AIBrix prefix-cache
(three runs): activity A_S 1.000 each, A_F 0.839/0.651/0.560, Delta +0.16/+0.35/+0.44
(every bootstrap CI excludes 0), SHARED 128-132 vs 38-39 ms idle; identification
32/120 (27%, Wilson 20-35%), real prompts 38/120 (32%), prime-only 15/120 (13%),
cache-hit 180/180 without salt and 9/120 with salts. Random control: Delta ~0, ID
7/120. Victim load in activity rounds stayed on one engine (0/94 active rounds with
>= 2 running on both engines), but in identification it was on both engines in 93/120
trials (78%) vs 0/120 for SGLang, vLLM router, and SMG cache-aware: a newly used
prefix is spread by AIBrix under its first burst. Ray Serve does not export vLLM
engine metrics in this app, so its check reads Ray Serve's
`ray_serve_replica_processing_queries`: 0 at 15 s and 30 s after closing 16 streams
(4,000 tokens), 32 and 30 with the streams held open
(`results/timing/cancel_check/sgpu8_rayserve_processing_queries.txt`). Run logs:
`results/timing/logs/`.

**Count-to-percentage map (Table II / text; pooled over three runs).** 100% = 120/120
(ID) or 180/180 (cache-hit, no salt); salted cache-hit SGLang 11/120 = 9%, AIBrix 9/120
= 8%, Ray 15/120 = 13%, vLLM router 3/120 = 3%, SMG 9/120 = 8%; ID Ray 54/120 = 45%,
AIBrix 32/120 = 27%, vLLM router 13/120 = 11%, SMG 5/120 = 4%, salt-first 14/120 = 12%,
full generations 75/120 = 63%; real prompts SGLang 97/120 = 81%, Ray 48/120 = 40%,
AIBrix 38/120 = 32%, vLLM router 22/120 = 18%, SMG 10/120 = 8%; prime-only SGLang
17/120 = 14%, AIBrix 15/120 = 13%, Ray 6/120 = 5%; controls 7-13/120 = 6-11%.
Percentages round halves up.

**Paper changes (2026-11-23).** Evaluation rewritten around Table II and Fig. 4
(setup: five routers, same-router ablation, three runs, real prompts, cancellation
check; results: cache-hit, salt-blind leak, salt-scoped null, ablation, robustness,
placement, SMG repair); Table I observable columns filled for all routers plus the
salt-first row and the vLLM "skewed" footnote; T defined at the start of Sec. IV-B;
threat model now covers fixed attacker salts; intro results paragraph, abstract,
contributions, discussion (affinity, limitations), and conclusion updated. Cuts to
stay at 8 pages: placement-audit and cancellation paragraphs, SMG replication
sentence, the "control shared resources" discussion paragraph, conclusion.

**Upstream disclosure (reported by the authors on 2026-11-23).** AIBrix salt-blind
prefix-cache routing (private email to maintainers@aibrix.ai), Ray Serve
PrefixCacheAffinityRouter (private email to security@anyscale.com), sglang-router 0.3.2
cache_aware (public GitHub issue, with the GPU-free reproduction
`docs/disclosure/sglang_router_salt_repro.py`: cache_aware 50/50 co-located vs random
0.42-0.50), and SMG image/template affinity (public GitHub issue). Texts are in
`docs/disclosure/`. The paper states the disclosure in Sec. VI ("Ethics and
disclosure") without issue numbers or links, which would identify the authors
under double-blind review; add them in the camera-ready version.
