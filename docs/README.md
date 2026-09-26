# Get On My Replica — Research Progress

Phase-by-phase results for the CS699 project: cache-aware routing as a cross-tenant side channel in distributed LLM serving.

## Phases

| # | RQ | Status | Document |
|---|-----|--------|----------|
| 1 | RQ1: Amplification | ✅ Complete | [rq1-amplification.md](rq1-amplification.md) |
| 2 | RQ2: Composition | ✅ Complete | [rq2-composition.md](rq2-composition.md) |
| 3 | RQ3: Persistence | ✅ Complete | [rq3-persistence.md](rq3-persistence.md) |
| 4 | RQ4: Residual leakage | ✅ Complete | [rq4-fingerprint.md](rq4-fingerprint.md) |
| 5 | RQ5: Defense | ✅ Complete | [rq5-defense.md](rq5-defense.md) |

## RQ Summary

- **RQ1 — Amplification:** Does cache-aware routing restore engine-level leakage that round-robin dilutes?
- **RQ2 — Composition:** With per-tenant cache salts in the engine, does the router still leak via placement?
- **RQ3 — Persistence:** Do router indexes and CPU/SSD KV tiers keep evidence longer than GPU memory?
- **RQ4 — Residual leakage:** After fixing the router's key namespace, do shared public prefixes and load-weighted routing still leak?
- **RQ5 — Defense:** Can a router respect the same isolation as the engine at modest cost?
