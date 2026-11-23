# Superseded placement-audit runs (2026-11-23) — do not cite

Kept only to document why they were discarded. The paper uses `results/affinity/`.

1. `1_prefix_reuse/` — first pass. Each seed's prefixes were reused across fields,
   and Ray's prefix tree persisted from a pilot, so Ray's seed-0 co-location fell in
   every field. Fixed with `validate_fix.py --fresh-per-field`.
2. `2_probe_order_and_orphan_router/` — second pass (fresh prefixes, probes in victim
   order). Its SGLang files came from an orphaned cache-aware router (see 3), so the
   "round-robin" control read 1.00. AIBrix/Ray files here are valid but superseded by
   the shuffled-order rerun.
3. `3_orphan_router/` — third pass (fresh, shuffled). The SGLang launcher renames itself
   `sglang::router`, so `pkill -f sglang_router.launch_router` missed a cache-aware
   router from pass 1. It held port 9203 and the metrics port; later launches failed to
   bind, and every SGLang file here was measured against that orphan (the round-robin
   control is therefore invalid). `scripts/run_affinity_sglang.sh` now refuses busy
   ports and checks that the router it started owns port 9203.
