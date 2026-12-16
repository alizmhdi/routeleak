# Cross-Router Survey

**Status:** 🟡 Partial — 1 router measured cleanly (stock SGLang), 1 partially (vllm_router), rest source-audit or infeasible single-node
**Date:** 2026-11-12
**Data:** `results/a100_mig2_qwen1.5b/router_vllm_router_n3.jsonl`, plus the RQ2 results for stock SGLang

The proposal's §5 audit table claims most shipped routers key their affinity index on prompt text only (salt-blind). This page records how far that was confirmed by **measurement** (not just source reading) on the single-A100 testbed, and where single-node hardware blocked a clean measurement.

## What a clean co-location measurement needs

The RQ2 co-location probe needs two things: (1) the router distributes distinct prefixes across workers (so placement carries prefix information), and (2) the operator can probe each worker's cache directly (ground truth). SGLang workers expose `/flush_cache` and `cached_tokens`, so any router placed in front of **SGLang** workers can be measured this way — provided the router actually spreads load.

## Results

| Router | Salt-blind (source)? | round_robin control | cache-aware co-location | Verdict |
|---|---|---|---|---|
| **SGLang gateway 0.3.2** (stock) | Yes | 0% co-location | **100%** (44/44–53/53), 0 hits | Clean — [RQ2](rq2-composition.md) |
| **vllm_router 0.1.17** | **Yes** (no `cache_salt`/`extra_key` in source) | 0% co-location, spread {0:3,1:3,2:3} | degenerate (see below) | Salt-blind confirmed; affinity not cleanly measurable over SGLang backends |
| vLLM production-stack, AIBrix, Ray Serve | audit (prior) | — | — | k8s / native-vLLM; not run here |
| llm-d, Dynamo | audit (prior) | — | — | k8s-native; infeasible single-node |

### vllm_router 0.1.17 (`vllm-router`, a Rust/pyo3 load balancer for vLLM)

- **Salt-blind: confirmed by source.** The package handles no `cache_salt` or `extra_key` anywhere; its cache-aware/kv-aware routing keys on prompt content only. This is a second, independently-published router matching the audit's prediction.
- **round_robin: clean.** Over the three SGLang workers it spreads distinct prefixes evenly ({0:3, 1:3, 2:3}) and co-location is 0% with the timing AUC at chance (0.476) — the control behaves correctly.
- **cache_aware: degenerate over SGLang backends.** Its cache-aware policy relies on KV-event feeds from the workers (`--kv-event-source`), which SGLang does not provide in the form it expects. Without them it funnels *all* distinct prefixes to a single worker ({1:9}). The RQ2 probe then reports 100% co-location, but that is **funnel** co-location, not prefix-specific affinity — it carries no information about which prefix the victim used, so it does not demonstrate the side channel. A clean measurement needs native vLLM workers publishing KV events.

## Feasibility walls on a single A100

- **No Kubernetes.** AIBrix, llm-d and Dynamo are k8s-native (gateway plugins, CRDs, inference-gateway). They do not run as a standalone process on one node, so they were not measured here; the proposal's source audit stands for them.
- **Native-vLLM routers need their own engine + KV events.** vllm_router cache-aware and Ray Serve's `PrefixCacheAffinityRouter` route on vLLM-internal cache state, so measuring them cleanly means standing up native vLLM workers (install vLLM, one server per MIG slice) and wiring KV events, rather than reusing the SGLang workers already up. That is a multi-hour setup with its own MIG/vLLM integration risk and was deferred.

## Takeaway

The composition failure — salt-blind cache-aware routing co-locating two tenants who send the same prefix, with the engine isolated — is **measured cleanly on the stock SGLang router** (RQ2) and the **gate-1 black-box attack is demonstrated on it** ([gate1-placement-oracle.md](gate1-placement-oracle.md)). A **second** router (`vllm_router`) is confirmed salt-blind by source, with its round-robin control measured clean; its cache-aware path needs native vLLM workers to measure, which is the main unfinished cross-router item. The k8s-native routers remain source-audit only on this hardware.

## Next (if pursued)

1. Stand up 2–3 native vLLM servers (one per MIG slice) and re-measure vllm_router cache-aware and Ray Serve `PrefixCacheAffinityRouter` with KV events wired. ~half a day.
2. Run the gate-1 oracle against whichever second router spreads, to show the attack is not SGLang-specific.
