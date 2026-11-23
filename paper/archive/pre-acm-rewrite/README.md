# ReplicaScope — workshop paper

Draft for a security workshop (USENIX-style 2-column article).

## Build

```bash
cd paper
tectonic main.tex          # preferred (ships on this machine)
# or: pdflatex main && bibtex main && pdflatex main && pdflatex main
# → main.pdf  (~6 pages, letter, 2-column)
```

Requires `tectonic` or a TeX distribution with `times`, `booktabs`, `hyperref`, `microtype`.

## Claims ↔ evidence map

| Claim in paper | Source |
|---|---|
| Salt drop on SGLang chat/generate | `docs/cross-router-audit.md` §3; `results/scan/sglang_*.json` |
| Co-location 1.00 independent of salt | audit §4; `routeleak/location_attack.py` |
| 20-way fingerprint top-1 1.00 (no salt) | audit §5; `results/real_attack.jsonl` |
| Contention activity AUC 1.00 under salt | audit §11–12; `results/contention/sglang_cache_aware_activity.json` |
| Membership top-1 1.00 at K=10 | audit §12.3; `results/contention/sglang_cache_aware_membership.json` |
| Covert channel 0.96 bit/s, BER 0 | audit §12.6; `results/contention/sglang_cache_aware_covert.json` |
| Attack×defense matrix | audit §12.2 |
| Real patched smg binary validation | audit §13; `results/fix/{STOCK,PATCHED}.json` |

## Figures

| File | Role |
|---|---|
| `figures/fig_system.tex` | TikZ — end-to-end stack (L1–L3) |
| `figures/fig_threat.tex` | TikZ — motivation: salt vs co-location/contention |
| `figures/fig_ttft.{pdf,png}` | Eval — active vs idle SHARED TTFT |
| `figures/fig_activity.{pdf,png}` | Eval — SHARED/FRESH AUC + specificity gap |
| `figures/fig_membership.{pdf,png}` | Eval — K-way membership under salt |
| `figures/fig_sensitivity.{pdf,png}` | Eval — AUC/TTFT vs victim concurrency |
| `figures/fig_matrix.{pdf,png}` | Eval — attack×defense matrix |
| `figures/fig_fix.{pdf,png}` | Eval — stock vs patched smg co-location |

Regenerate plots from result JSONs:

```bash
/tmp/paperfigs/bin/python paper/make_figures.py   # or any venv with matplotlib
tectonic paper/main.tex
```

## Notes for submission

- Swap `\documentclass` / geometry for the target workshop style (WOOT, NDSS workshop, EuroS&P workshops, etc.).
- Fill author block; currently a draft line.
- Re-run the related-work arXiv sweep before camera-ready (`docs/related-work.md` §4).
- Anonymous / non-anonymous toggle per venue.
- Current draft is ~8 pages with figures (tighten floats / cut tables if the venue is 6pp).
