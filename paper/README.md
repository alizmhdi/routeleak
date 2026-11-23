# ReplicaScope — ACM paper

Fresh conference-format rewrite using the actual `acmart` class (`sigconf`),
with standard ACM fonts, margins, and column dimensions. The `nonacm` option
suppresses publication metadata because no venue, DOI, rights information, or
conference dates have been selected. Keywords and CCS Concepts are omitted
at the author's request. The author block and PDF author metadata are blank.
Add author details only when preparing a named submission. This is an
9-page working draft including references, not a venue-specific submission.

## Read and edit

- `main.pdf`: compiled paper.
- `main.tex`: title, abstract, author metadata, section includes, conclusion.
- `sections/`: introduction, background/problem statement, attack model,
  design, evaluation, defenses/limitations, and related work.
- `refs.bib`: references checked against primary paper pages and project sources.
- `figures/`: six vector result plots (PDF + PNG) and two editable TikZ diagrams.
- `EVIDENCE.md`: result provenance, source/code discrepancies, and claim boundaries.
- `generated/statistics.json`: recomputed statistics and SHA-256 input hashes.
- `archive/pre-acm-rewrite/`: untouched snapshot of the previous paper and figures.

## Build the PDF

From this directory:

```sh
tectonic main.tex
# or
make pdf
```

Tectonic's bundle supplies `acmart` and `ACM-Reference-Format`. The local build
used Tectonic 0.17.0 and its bundled acmart 1.83. A full TeX distribution can also
build with `latexmk -pdf main.tex`. An initial Tectonic build may need network
access to download missing TeX packages. Standard font lookup diagnostics from
Tectonic are not missing-font errors; PDF font embedding is checked separately.

## Rebuild the figures

From the repository root, using Python 3.10+:

```sh
python3 -m venv /tmp/replicascope-paper-env
/tmp/replicascope-paper-env/bin/pip install -r paper/requirements.txt
MPLCONFIGDIR=/tmp/replicascope-mpl /tmp/replicascope-paper-env/bin/python paper/make_figures.py
cd paper
tectonic main.tex
```

The figure script reads saved results, verifies raw activity AUCs and identification
counts against their summaries, and writes six vector PDFs at final printed size, PNG previews, and a
statistics/provenance manifest. It does not run GPU experiments or change results.
AUC intervals use 3,000 paired-row bootstrap draws with seed 20261115; accuracy
intervals use Wilson's method. The fix plot shows every recorded seed and recomputes 95% Student t intervals
(df=4) across the five rounded seed-level rates. The original result files,
including their earlier normal intervals, remain untouched.

## STALA 2027 submission

`stala/main.tex` is the submission build (NDSS 2027 IEEEtran template,
anonymous, 8-page body limit excluding references). Build with
`cd stala && tectonic main.tex`. It shares `sections/` and `figures/` with the
ACM working draft (`main.tex`), which still builds.

## Figure guide

1. `fig-motivation.tex` + `fig_teaser_trace` (Fig. 1): salting isolates KV
   state but not placement; raw per-round probe latencies on SGLang.
2. `fig-pipeline.tex` (Fig. 2): the three-stage ReplicaScope pipeline and the
   operator-only / API-visible evidence boundary.
3. `fig-keyorder.tex` (Fig. 3): why the namespace marker must precede the text.
4. `fig_identification` (Fig. 4): cache-hit vs. contention oracle and per-trial latencies.
5. `fig_activity` (Fig. 5): SHARED/FRESH AUC dumbbell with prefix-selectivity deltas.
6. `fig_sensitivity` (Fig. 6): concurrency sweep per router.
7. `fig_affinity` (Fig. 7): cross-router placement audit (SGLang 0.3.2, AIBrix
   0.8.0, Ray Serve 2.52) over recording backends, prefix-affine policy vs.
   each router's non-affine control. Data: `results/affinity/`, produced on
   sgpu8 by `scripts/run_affinity.sh` and `scripts/run_affinity_sglang.sh`
   (GPU-free; Ray runs its real ingress/server/router with the engine replaced
   by `routeleak/rayserve_recording_engine.py`).
8. `fig_fix` (Fig. 8): stock/patched SMG placement, with all five seeds visible.

Superseded figures are kept in `archive/pre-stala-polish/figures/`.

The source ZIP contains the LaTeX, bibliography, figures, and compiled PDF for
uploading to Overleaf. Statistical regeneration needs the repository's saved
`results/` files, which are referenced by the analysis script but not duplicated
inside the ZIP.
