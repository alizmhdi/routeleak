"""Unified router side-channel scanner.

One entry point that runs the whole framework against a router sitting in front of
recording mock backends (aibrix/mock_backend.py) and emits a per-bug-class verdict
matrix. It composes the two probes:

  * fidelity_audit.run_audit  -> request-fidelity (dropped/changed/injected fields),
                                 credential leak, control-header injection, desync.
  * location_attack.measure   -> routing-key completeness: co-location when victim
                                 and attacker differ only in one field.

Bug classes reported (each is a cross-tenant side channel or an isolation break):

  salt_drop            cache_salt / extra_key stripped before the engine (isolation off)
  credential_leak      tenant Authorization/Cookie/API-key/org reach a shared backend
  control_header_inj   client-set routing-control header reaches backend (replica steer)
  desync               duplicate-key: router routes on one value, engine resolves another
  coloc:<field>        routing key ignores an engine-relevant field -> placement channel
                       (field in: cache_salt, extra_key, lora_path, image,
                        chat_template_kwargs, routing_header)

Usage:
  python routeleak/scan_router.py --name vllm-router-0.1.17 \
      --router http://127.0.0.1:9203 --backends http://127.0.0.1:9201,http://127.0.0.1:9202 \
      --endpoint chat --out results/scan/vllm_router.json
"""
import argparse
import asyncio
import json

import httpx

import fidelity_audit as F
import location_attack as L

COLOC_FIELDS = ["none", "salt", "extra_key", "lora_path", "image",
                "chat_template_kwargs", "routing_header"]
SALT_ENDPOINTS = ["chat_full", "completions_full", "generate_full",
                  "responses_full", "embeddings_full"]


def _classify(fid, coloc):
    """Collapse the raw probe output into per-bug-class verdicts."""
    cls = {}

    # salt / extra_key drop, per endpoint reached
    salt_drop, ek_drop = [], []
    for ep in SALT_ENDPOINTS:
        r = fid["fidelity"].get(ep)
        if not r or not r.get("reached_backend"):
            continue
        if "cache_salt" in r.get("dropped", []):
            salt_drop.append(r["path"])
        if "extra_key" in r.get("dropped", []):
            ek_drop.append(r["path"])
    cls["salt_drop"] = {"present": bool(salt_drop), "endpoints": sorted(set(salt_drop))}
    cls["extra_key_drop"] = {"present": bool(ek_drop), "endpoints": sorted(set(ek_drop))}

    # credential leak: any fidelity case where a credential header reached backend
    creds = set()
    for r in fid["fidelity"].values():
        for k in r.get("credential_leak", []):
            creds.add(k)
    cls["credential_leak"] = {"present": bool(creds), "headers": sorted(creds)}

    # control-header injection
    cc = fid.get("control_headers", {})
    fwd = cc.get("forwarded_to_backend", [])
    cls["control_header_inj"] = {"present": bool(fwd), "headers": fwd}

    # desync (duplicate cache_salt key)
    d = fid["robust"].get("duplicate_salt_keys", {}).get("desync")
    if d:
        cls["desync"] = {
            "present": bool(d.get("both_forwarded")),  # the exploitable variant
            "both_forwarded": d.get("both_forwarded"),
            "collapsed_by_router": d.get("collapsed_by_router"),
            "engine_keeps": d.get("backend_parsed_value"),
        }
    else:
        cls["desync"] = {"present": False}

    # robustness: router died on any malformed input
    died = [n for n, r in fid["robust"].items() if r.get("router_alive_after") is False]
    cls["router_crash"] = {"present": bool(died), "cases": died}

    # co-location per field
    for v, r in coloc.items():
        if v == "none":
            continue
        cls[f"coloc:{v}"] = {
            "present": bool(r.get("leak")),
            "rate": r.get("co_location_rate"),
            "baseline": r.get("baseline"),
        }
    cls["_affinity_control_none"] = coloc.get("none", {}).get("co_location_rate")
    return cls


async def scan(name, router, backends, endpoint, prefixes, concurrency,
               attack_conc, model, seed, fields):
    fid = F.run_audit(name, router, backends)
    coloc = {}
    async with httpx.AsyncClient() as c:
        for v in fields:
            coloc[v] = await L.measure(c, router, backends, endpoint, v, prefixes,
                                       concurrency=concurrency, attack_conc=attack_conc,
                                       model=model, seed=seed)
    report = {"router": name, "url": router, "endpoint": endpoint,
              "fidelity": fid, "co_location": coloc,
              "verdict": _classify(fid, coloc)}
    return report


def print_matrix(report):
    v = report["verdict"]
    print(f"\n================ SIDE-CHANNEL SCAN: {report['router']} ================")
    print(f"  endpoint={report['endpoint']}  affinity-control(none)={v['_affinity_control_none']}")

    def mark(b):
        return "VULNERABLE" if b else "ok"

    rows = [
        ("salt_drop", v["salt_drop"]["present"], ",".join(v["salt_drop"]["endpoints"])),
        ("extra_key_drop", v["extra_key_drop"]["present"], ",".join(v["extra_key_drop"]["endpoints"])),
        ("credential_leak", v["credential_leak"]["present"], ",".join(v["credential_leak"]["headers"])),
        ("control_header_inj", v["control_header_inj"]["present"], ",".join(v["control_header_inj"]["headers"])),
        ("desync", v["desync"]["present"], f"engine_keeps={v['desync'].get('engine_keeps')!r}"),
        ("router_crash", v["router_crash"]["present"], ",".join(v["router_crash"]["cases"])),
    ]
    for field in ["salt", "extra_key", "lora_path", "image", "chat_template_kwargs", "routing_header"]:
        c = v.get(f"coloc:{field}")
        if c:
            rows.append((f"coloc:{field}", c["present"], f"rate={c['rate']} base={c['baseline']}"))
    for name, bad, detail in rows:
        print(f"  {name:22s} {mark(bad):11s} {detail}")


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--router", required=True)
    ap.add_argument("--backends", required=True)
    ap.add_argument("--endpoint", default="chat", choices=["chat", "completions", "generate"])
    ap.add_argument("--prefixes", type=int, default=30)
    ap.add_argument("--concurrency", type=int, default=16)
    ap.add_argument("--attack-concurrency", type=int, default=1)
    ap.add_argument("--model", default="mock")
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--fields", default=",".join(COLOC_FIELDS),
                    help="comma list of --vary fields to measure")
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    fields = [f for f in a.fields.split(",") if f]
    report = await scan(a.name, a.router, a.backends.split(","), a.endpoint,
                        a.prefixes, a.concurrency, a.attack_concurrency, a.model,
                        a.seed, fields)
    if a.out:
        import os
        os.makedirs(os.path.dirname(a.out) or ".", exist_ok=True)
        with open(a.out, "w") as f:
            f.write(json.dumps(report, indent=1, default=str))
    F.print_summary(report["fidelity"])
    print_matrix(report)


if __name__ == "__main__":
    asyncio.run(main())
