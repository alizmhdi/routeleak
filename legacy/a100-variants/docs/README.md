# ReplicaScope — Research Progress

Phase-by-phase results for the CS699 project: cache-aware routing as a cross-tenant side channel in distributed LLM serving.

**Current direction:** [proposal.md](proposal.md) — ReplicaScope: a black-box placement side channel that survives correct engine salting, a cross-router audit, and a principal-scoped routing-identity defense. The RQ1–RQ5 results below are preliminary evidence for it.

## Phases

| # | RQ | Status | Document |
|---|-----|--------|----------|
| 1 | RQ1: Amplification | ✅ Complete | [rq1-amplification.md](rq1-amplification.md) |
| 2 | RQ2: Composition | ✅ Complete | [rq2-composition.md](rq2-composition.md) |
| 3 | RQ3: Persistence | ✅ Complete | [rq3-persistence.md](rq3-persistence.md) |
| 4 | RQ4: Residual leakage | ✅ Complete | [rq4-fingerprint.md](rq4-fingerprint.md) |
| 5 | RQ5: Defense | ✅ Complete | [rq5-defense.md](rq5-defense.md) |
| 6 | Defense prototype: salt-aware router | ✅ Complete | [defense-salt-aware-router.md](defense-salt-aware-router.md) |
| 7 | A100 reproduction: RQ2 + defense on MIG, Qwen2.5-1.5B | ✅ Complete | [a100-reproduction.md](a100-reproduction.md) |
| 8 | Gate 1: black-box placement oracle (the attack) | ✅ Attack demonstrated | [gate1-placement-oracle.md](gate1-placement-oracle.md) |
| 9 | Cross-router survey (SGLang, vllm_router) | 🟡 Partial | [router-survey.md](router-survey.md) |
| — | Related work & positioning | ✅ Upstream history + literature search | [related-work.md](related-work.md) |

## RQ Summary

- **RQ1 — Amplification:** Does cache-aware routing restore engine-level leakage that round-robin dilutes?
- **RQ2 — Composition:** With per-tenant cache salts in the engine, does the router still leak via placement?
- **RQ3 — Persistence:** Do router indexes and CPU/SSD KV tiers keep evidence longer than GPU memory?
- **RQ4 — Residual leakage:** After fixing the router's key namespace, do shared public prefixes and load-weighted routing still leak?
- **RQ5 — Defense:** Can a router respect the same isolation as the engine at modest cost?
