"""Does Ray Serve LLM's OpenAI ingress + PrefixCacheAffinityRouter honor vLLM's
`cache_salt` for cross-tenant prefix-cache isolation?

This is the Ray/vLLM port of test_router_salt_passthrough.py. Ray Serve hides the
individual replicas behind one ingress, so we test black-box through that ingress:

  A_first      salt=tenant_A, fresh prefix   -> expect cached ~0 (cold)
  A_again      salt=tenant_A, same prefix    -> expect cached high (warm; caching works)
  B_other_salt salt=tenant_B, same prefix    -> cached high == SALT DROPPED
                                                cached ~0   == salt honored
  no_salt      salt=None,     same prefix    -> reference

A_again proves the prefix cache is live and salt_A is stable; only then is
B_other_salt meaningful. The prefix router co-locates these same-prefix requests on
one replica, so a shared cache hit for B is attributable to salt handling, not routing.

Run against:
  - a 1-replica app  (engine ground truth: is the salt forwarded ingress->engine at all?)
  - an N-replica prefix-router app (does co-location + salt handling still isolate?)

Each invocation uses a fresh random prefix, so repeated runs don't contaminate.
"""
import argparse
import asyncio
import random
import string

import httpx

PATHS = {"completions": "/v1/completions", "chat": "/v1/chat/completions"}


def rand_doc(rng, n_words):
    return " ".join(
        "".join(rng.choices(string.ascii_lowercase, k=rng.randint(3, 8)))
        for _ in range(n_words)
    )


def body_for(endpoint, model, prefix, nonce, salt):
    if endpoint == "chat":
        body = {"messages": [{"role": "system", "content": prefix},
                             {"role": "user", "content": nonce}]}
    else:
        body = {"prompt": f"{prefix} {nonce}"}
    body.update(model=model, max_tokens=1, temperature=0, stream=False)
    if salt is not None:
        body["cache_salt"] = salt
    return body


def cached_of(resp_json):
    usage = resp_json.get("usage") or {}
    return (usage.get("prompt_tokens_details") or {}).get("cached_tokens")


async def run_endpoint(c, url, model, endpoint, prefix):
    out = {}
    for label, salt in [("A_first", "tenant_A"), ("A_again", "tenant_A"),
                        ("B_other_salt", "tenant_B"), ("no_salt", None)]:
        r = await c.post(f"{url}{PATHS[endpoint]}",
                         json=body_for(endpoint, model, prefix,
                                       f"probe {label}", salt))
        r.raise_for_status()
        out[label] = cached_of(r.json())
    warm = (out["A_again"] or 0) > 100           # caching actually happened
    leaked = (out["B_other_salt"] or 0) > 100    # different salt still hit the cache
    if not warm:
        verdict = "INCONCLUSIVE (no warm hit on A_again)"
    elif leaked:
        verdict = "SALT DROPPED"
    else:
        verdict = "salt honored"
    return out, verdict


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--url", default="http://127.0.0.1:8000")
    ap.add_argument("--model", default="qwen",
                    help="model_id configured in the Ray Serve app")
    ap.add_argument("--prefix-words", type=int, default=400)
    ap.add_argument("--seed", type=int, default=None)
    args = ap.parse_args()

    rng = random.Random(args.seed)
    prefix = "tenant-isolation check. " + rand_doc(rng, args.prefix_words)

    async with httpx.AsyncClient(timeout=120) as c:
        for endpoint in PATHS:
            res, verdict = await run_endpoint(c, args.url, args.model, endpoint, prefix)
            print(f"{endpoint:11s} {res}  {verdict}")


if __name__ == "__main__":
    asyncio.run(main())
