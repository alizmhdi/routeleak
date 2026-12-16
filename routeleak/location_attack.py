"""Routing-key completeness / location (placement) probe against a cache-aware router.

Original question (--vary salt): when an attacker sends the victim's prefix with the
attacker's OWN (different) cache_salt, does the router co-locate the attacker onto the
victim's replica? If yes, the placement side channel exists and SURVIVES correct
salting, because routing keys on prefix text, not on the salt.

Generalized question (--vary FIELD): the victim and attacker send the SAME prefix TEXT
but differ ONLY in FIELD. If they still co-locate, the router's routing key ignores
FIELD. That is a bug whenever the *engine* treats FIELD as cache-/output-relevant:

  salt / extra_key      engine partitions its KV cache by these -> co-location means
                        the placement channel survives correct isolation (ReplicaScope).
  lora_path             different adapter = different output; same routing key means the
                        router cannot keep adapters apart (and on some policies the salt
                        namespace is skipped entirely).
  image                 same text, different image = different prompt to the engine, but a
                        text-only routing key collides them -> wrong-replica affinity and a
                        cross-request cache-collision risk.
  chat_template_kwargs  e.g. enable_thinking=true/false renders a different prompt; a
                        text-only key ignores it.
  routing_header        attacker sets a trusted routing-control header (x-smg-routing-key,
                        x-session-id, ...) to DIRECTLY pin the victim's replica -- a
                        co-location primitive that needs no shared prefix at all. Here a
                        HIGH co-location rate with DISTINCT prefixes is the finding.

The inverse reading is the defense check: a router that correctly namespaces FIELD should
drop co-location to the random baseline when only FIELD differs.

Ground truth comes from mock backends' /_audit endpoint (which replica served each
request). A black-box attacker could not read these; we use them only to measure.

Procedure:
  1. reset backend audits
  2. VICTIM primes N distinct prefixes (salt=victim), concurrently so the router
     spreads them across replicas
  3. read audits -> {prompt_sha: victim_replica}
  4. reset audits
  5. ATTACKER re-sends each prefix (salt=attacker, a DIFFERENT value)
  6. read audits -> {prompt_sha: attacker_replica}
  7. co-location rate = fraction of prefixes with attacker_replica == victim_replica
     random baseline = sum_r (frac_r^2)  (prob. of landing on same replica by chance)

A co-location rate >> baseline means the router deterministically sends the attacker
to the victim's replica based on the shared prefix -> location attack precondition met.
"""
import argparse
import asyncio
import collections
import random
import string

import httpx

PATHS = {"completions": "/v1/completions", "chat": "/v1/chat/completions",
         "generate": "/generate"}


def rand_doc(rng, n):
    return " ".join("".join(rng.choices(string.ascii_lowercase, k=rng.randint(4, 9)))
                    for _ in range(n))


# Fields that, when varied between victim and attacker, SHOULD change the routing
# key if the router mirrors the engine's cache namespace.
VARY_FIELDS = ("salt", "extra_key", "lora_path", "image", "chat_template_kwargs",
               "routing_header", "none")

# Trusted routing-control headers to abuse under --vary routing_header. Value is a
# per-prefix sentinel so victim and attacker deterministically land together.
ROUTING_HEADER = "x-smg-routing-key"


def body_for(endpoint, prefix, salt, model, vary="salt", side="victim", tag=""):
    """Build a request. `side` is 'victim' or 'attacker'; they differ only in `vary`."""
    v = (side == "attacker")

    def chat():
        content = prefix
        msg = {"role": "system", "content": content}
        b = {"messages": [msg, {"role": "user", "content": "q"}]}
        return b

    if endpoint == "chat":
        b = chat()
    elif endpoint == "generate":
        b = {"text": prefix + " q", "sampling_params": {"max_new_tokens": 1}}
    else:
        b = {"prompt": prefix + " q"}
    b.update(model=model, max_tokens=1, temperature=0)

    # Baseline: both sides fully salted and identical except for the varied field.
    b["cache_salt"] = salt

    if vary == "salt":
        pass  # salt already differs (victim vs attacker salt passed in)
    elif vary == "none":
        b["cache_salt"] = "tenant_shared"  # identical requests -> pure affinity control
    elif vary == "extra_key":
        b["cache_salt"] = "tenant_shared"
        b["extra_key"] = "attacker_ek" if v else "victim_ek"
    elif vary == "lora_path":
        b["cache_salt"] = "tenant_shared"
        b["lora_path"] = "adapter_attacker" if v else "adapter_victim"
    elif vary == "image":
        b["cache_salt"] = "tenant_shared"
        if endpoint == "chat":
            # prefix stays a text part (shared routing text + stable prompt hash);
            # only the attached image bytes differ between victim and attacker.
            b["messages"][0]["content"] = [
                {"type": "text", "text": prefix},
                {"type": "image_url", "image_url": {
                    "url": "data:image/png;base64," + ("QUJD" if v else "WFla")}}]
        else:
            b["prompt"] = prefix + " q"
            b["image_data"] = "QUJD" if v else "WFla"
    elif vary == "chat_template_kwargs":
        b["cache_salt"] = "tenant_shared"
        b["chat_template_kwargs"] = {"enable_thinking": bool(v)}
    elif vary == "routing_header":
        b["cache_salt"] = "tenant_shared"
    return b


async def reset(c, backends):
    for b in backends:
        try:
            await c.get(f"{b}/_audit/reset")
        except Exception:
            pass


async def read_audit(c, backends, key="prompt_sha"):
    """Map a per-request identity -> serving pod. `key` is 'prompt_sha' (same-prefix
    matching) or a header name (routing_header mode, where prefixes differ)."""
    m = {}
    for b in backends:
        try:
            j = (await c.get(f"{b}/_audit")).json()
        except Exception:
            continue
        for req in j.get("requests", []):
            if key == "prompt_sha":
                ident = req.get("prompt_sha")
            else:
                ident = req.get("headers", {}).get(key)
            if ident:
                m[ident] = req["pod"]
    return m


async def send_all(c, router, endpoint, prefixes, salt, model, concurrency,
                   vary="salt", side="victim", extra_headers=None):
    sem = asyncio.Semaphore(concurrency)
    path = PATHS[endpoint]

    async def one(i, prefix):
        async with sem:
            # extra_headers: deployment-level headers sent by every client, e.g.
            # AIBrix's `routing-strategy` policy selector. Same on both sides.
            headers = dict(extra_headers or {})
            if vary == "routing_header":
                # Same per-trial routing key on both sides -> if the router honors it,
                # victim and attacker co-locate DESPITE distinct prefixes.
                headers[ROUTING_HEADER] = f"trial-{i}"
            try:
                await c.post(f"{router}{path}", headers=headers,
                             json=body_for(endpoint, prefix, salt, model, vary, side),
                             timeout=60)
            except Exception:
                pass
    await asyncio.gather(*(one(i, p) for i, p in enumerate(prefixes)))


def verdict_for(vary, rate, baseline, margin=0.2):
    """Human verdict for a co-location measurement."""
    leak = rate > baseline + margin
    if vary == "routing_header":
        return ("CLIENT-CONTROLLED PLACEMENT (header pins replica, no shared prefix)"
                if leak else "routing header not honored / not a selector")
    if vary in ("salt", "extra_key", "lora_path", "image", "chat_template_kwargs"):
        return (f"ROUTING KEY IGNORES {vary} (co-location survives it -> "
                f"engine-relevant field not namespaced)"
                if leak else f"routing key honors {vary} (co-location at chance)")
    return ("affinity present (same requests co-locate)"
            if leak else "no affinity / round-robin")


async def measure(c, router, backends, endpoint="chat", vary="salt", prefixes=40,
                  prefix_words=120, concurrency=16, attack_conc=1, model="mock",
                  control=False, seed=0, margin=0.2, extra_headers=None, settle=0.0,
                  shuffle_probes=False):
    """Measure co-location for a single `vary` field. Returns a result dict.

    Reusable core shared by the CLI and scan_router.py so the whole framework
    routes through one implementation.
    """
    rng = random.Random(seed)
    prefs = [f"loc-trial-{i} " + rand_doc(rng, prefix_words) for i in range(prefixes)]
    match_key = ROUTING_HEADER if vary == "routing_header" else "prompt_sha"

    await reset(c, backends)
    await send_all(c, router, endpoint, prefs, "tenant_victim", model, concurrency,
                   vary, "victim", extra_headers)
    vmap = await read_audit(c, backends, match_key)
    await reset(c, backends)
    if settle:
        # let the victim burst drain from the router's view of replica load
        await asyncio.sleep(settle)
    if vary == "routing_header":
        atk = [f"attacker-fresh-{i} " + rand_doc(rng, prefix_words) for i in range(prefixes)]
    elif control:
        atk = [f"control-fresh-{i} " + rand_doc(rng, prefix_words) for i in range(prefixes)]
    else:
        atk = list(prefs)
    if shuffle_probes:
        # Probe in random order. Replaying the victim's order lets a strict
        # round-robin counter put the i-th probe on the i-th victim's replica,
        # which looks like affinity but is only order alignment.
        rng.shuffle(atk)
    await send_all(c, router, endpoint, atk, "tenant_attacker", model,
                   attack_conc or concurrency, vary, "attacker", extra_headers)
    amap = await read_audit(c, backends, match_key)

    shared = [s for s in vmap if s in amap]
    coloc = [s for s in shared if vmap[s] == amap[s]]
    dist = collections.Counter(vmap.values())
    total = sum(dist.values())
    baseline = sum((n / total) ** 2 for n in dist.values()) if total else float("nan")
    rate = len(coloc) / len(shared) if shared else float("nan")
    return {
        "vary": vary, "endpoint": endpoint, "measured": len(shared), "prefixes": prefixes,
        "replica_spread": dict(dist), "replicas_used": len(dist),
        "probe_replica_spread": dict(collections.Counter(amap.values())),
        "co_location_rate": round(rate, 3), "baseline": round(baseline, 3),
        "leak": bool(rate > baseline + margin),
        "verdict": verdict_for(vary, rate, baseline, margin),
    }


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", required=True)
    ap.add_argument("--backends", required=True,
                    help="comma-separated mock base URLs (ground truth)")
    ap.add_argument("--endpoint", default="completions", choices=list(PATHS))
    ap.add_argument("--model", default="mock")
    ap.add_argument("--prefixes", type=int, default=40)
    ap.add_argument("--prefix-words", type=int, default=120)
    ap.add_argument("--concurrency", type=int, default=16,
                    help="priming (victim) concurrency; high to spread replicas")
    ap.add_argument("--attack-concurrency", type=int, default=0,
                    help="attacker probe concurrency (0 = same as --concurrency); "
                         "set 1 to mimic a real low-rate attacker, so load balancing "
                         "does not override cache affinity")
    ap.add_argument("--vary", default="salt", choices=VARY_FIELDS,
                    help="field that differs between victim and attacker (see module "
                         "docstring). co-location despite this field differing = the "
                         "router's routing key ignores it.")
    ap.add_argument("--control", action="store_true",
                    help="negative control: attacker sends FRESH prefixes "
                         "(co-location should fall to baseline)")
    ap.add_argument("--seed", type=int, default=0)
    a = ap.parse_args()
    backends = a.backends.split(",")
    async with httpx.AsyncClient() as c:
        r = await measure(c, a.router, backends, a.endpoint, a.vary, a.prefixes,
                          a.prefix_words, a.concurrency, a.attack_concurrency, a.model,
                          a.control, a.seed)
    print(f"router={a.router} endpoint={a.endpoint} vary={a.vary}")
    print(f"  requests measured: {r['measured']}/{r['prefixes']}")
    print(f"  victim replica spread: {r['replica_spread']}  (replicas used: {r['replicas_used']})")
    print(f"  CO-LOCATION RATE (attacker lands on victim's replica): {r['co_location_rate']:.2f}")
    print(f"  random-routing baseline: {r['baseline']:.2f}")
    print(f"  -> {r['verdict']}")


if __name__ == "__main__":
    asyncio.run(main())
