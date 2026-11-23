"""End-to-end validation of the smg routing-key-completeness fix.

Runs the co-location (placement) probe from location_attack.py against a single
running router (stock or patched smg) over mock backends, for each `--vary`
field, averaged over several seeds, and reports mean co-location +/- stdev with
a bootstrap-free normal CI. Compare the stock vs patched JSON to show the fix
drops image / chat_template_kwargs co-location to the random baseline while
leaving text-only (`none`) affinity intact.

The patched router folds a digest of non-text content parts and
chat_template_kwargs into the cache namespace (prepended marker, diverges at
position 0), so same-text-different-media requests land in distinct namespaces
exactly like a differing cache_salt.
"""
import argparse
import asyncio
import json
import math
import statistics

import httpx

from location_attack import measure

FIELDS = ("none", "image", "chat_template_kwargs", "lora_path", "extra_key", "salt")


async def run(a):
    backends = a.backends.split(",")
    fields = [f for f in a.fields.split(",") if f]
    headers = dict(h.split(":", 1) for h in a.header)
    headers = {k.strip(): v.strip() for k, v in headers.items()}
    out = {"router": a.router, "tag": a.tag, "prefixes": a.prefixes,
           "seeds": a.seeds, "endpoint": a.endpoint, "headers": headers,
           "fields": {}}
    # --fresh-per-field: every (field, seed) measurement draws its own prefixes.
    # Routers whose prefix index persists across measurements (Ray's detached
    # prefix-tree actor, SGLang's radix tree) otherwise see the same text again
    # in the next field, and stale entries from earlier measurements can attach
    # that text to more than one replica.
    out["fresh_per_field"] = a.fresh_per_field
    out["seed_base"] = a.seed_base
    out["settle_s"] = a.settle
    out["shuffle_probes"] = a.shuffle_probes
    async with httpx.AsyncClient() as c:
        for fi, v in enumerate(fields):
            rates, baselines, spreads, pspreads = [], [], [], []
            for s in range(a.seeds):
                seed = a.seed_base + (1000 * (fi + 1) if a.fresh_per_field else 0) + s
                r = await measure(c, a.router, backends, a.endpoint, v, a.prefixes,
                                  a.prefix_words, a.concurrency, a.attack_concurrency,
                                  a.model, control=False, seed=seed,
                                  extra_headers=headers, settle=a.settle,
                                  shuffle_probes=a.shuffle_probes)
                spreads.append(r["replica_spread"])
                pspreads.append(r.get("probe_replica_spread"))
                if not math.isnan(r["co_location_rate"]):
                    rates.append(r["co_location_rate"])
                    baselines.append(r["baseline"])
            if rates:
                mean = statistics.fmean(rates)
                sd = statistics.pstdev(rates) if len(rates) > 1 else 0.0
                half = 1.96 * sd / math.sqrt(len(rates)) if len(rates) > 1 else 0.0
                out["fields"][v] = {
                    "mean_coloc": round(mean, 3),
                    "stdev": round(sd, 3),
                    "ci95": [round(mean - half, 3), round(mean + half, 3)],
                    "mean_baseline": round(statistics.fmean(baselines), 3),
                    "n_seeds": len(rates),
                    "per_seed": [round(x, 3) for x in rates],
                    "victim_replica_spread": spreads,
                    "probe_replica_spread": pspreads,
                }
            else:
                out["fields"][v] = {"mean_coloc": None, "note": "no measurements",
                                    "victim_replica_spread": spreads}
    print(json.dumps(out, indent=2))
    if a.save:
        with open(a.save, "w") as f:
            json.dump(out, f, indent=2)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", required=True)
    ap.add_argument("--backends", required=True)
    ap.add_argument("--tag", default="")
    ap.add_argument("--endpoint", default="chat")
    ap.add_argument("--model", default="mock")
    ap.add_argument("--prefixes", type=int, default=60)
    ap.add_argument("--prefix-words", type=int, default=120)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--attack-concurrency", type=int, default=1)
    ap.add_argument("--seeds", type=int, default=5)
    ap.add_argument("--fields", default=",".join(FIELDS),
                    help="comma list of --vary fields (default: the SMG study's six)")
    ap.add_argument("--fresh-per-field", action="store_true",
                    help="draw new prefixes for every (field, seed) measurement")
    ap.add_argument("--seed-base", type=int, default=0,
                    help="offset added to every seed (keeps runs on one router disjoint)")
    ap.add_argument("--shuffle-probes", action="store_true",
                    help="send the probes in random order (needed for round-robin controls)")
    ap.add_argument("--settle", type=float, default=0.0,
                    help="seconds to wait between victim priming and the probes")
    ap.add_argument("--header", action="append", default=[],
                    help="extra 'Name: value' header on every request (repeatable)")
    ap.add_argument("--save", default="")
    asyncio.run(run(ap.parse_args()))


if __name__ == "__main__":
    main()
