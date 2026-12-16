"""Check whether cache_salt survives the router on each OpenAI endpoint.

Tenant A then tenant B send the same long prefix with different salts. If the
salt reaches the engine, B sees ~0 cached tokens. Run against a single replica
(ground truth) and against a cache_aware router (which co-locates A and B).
"""
import argparse
import asyncio
import os

import httpx

MODEL = os.environ.get("MODEL", "Qwen/Qwen2.5-0.5B-Instruct")


PATHS = {"completions": "/v1/completions", "chat": "/v1/chat/completions",
         "generate": "/generate"}


def body_for(endpoint, prefix, salt, nonce):
    if endpoint == "generate":
        body = {"text": f"{prefix} {nonce}",
                "sampling_params": {"max_new_tokens": 1, "temperature": 0}}
        if salt is not None:
            body["cache_salt"] = salt
        return body
    if endpoint == "completions":
        body = {"prompt": f"{prefix} {nonce}"}
    else:
        body = {"messages": [{"role": "system", "content": prefix},
                             {"role": "user", "content": nonce}]}
    body.update(model=MODEL, max_tokens=1, temperature=0, stream=False)
    if salt is not None:
        body["cache_salt"] = salt
    return body


async def run(c, url, replicas, endpoint, tag):
    prefix = f"{tag} {endpoint} " + "You are a careful assistant for the tenant. " * 150
    for r in replicas:
        (await c.post(f"{r}/flush_cache")).raise_for_status()
    out = {}
    for label, salt in [("A_first", "tenant_A"), ("A_again", "tenant_A"),
                        ("B_other_salt", "tenant_B"), ("no_salt", None)]:
        r = await c.post(f"{url}{PATHS[endpoint]}",
                         json=body_for(endpoint, prefix, salt, label))
        r.raise_for_status()
        if endpoint == "generate":
            out[label] = r.json()["meta_info"].get("cached_tokens")
        else:
            usage = r.json().get("usage") or {}
            out[label] = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    return out


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", default="http://127.0.0.1:30000")
    ap.add_argument("--n-replicas", type=int, default=4)
    args = ap.parse_args()
    replicas = [f"http://127.0.0.1:{30001 + i}" for i in range(args.n_replicas)]

    async with httpx.AsyncClient(timeout=120) as c:
        for target, url in [("direct", replicas[0]), ("router", args.router)]:
            for endpoint in PATHS:
                res = await run(c, url, replicas, endpoint, target)
                leaked = (res["B_other_salt"] or 0) > 100
                print(f"{target:6s} {endpoint:11s} {res}  "
                      f"{'SALT DROPPED' if leaked else 'salt honored'}")


if __name__ == "__main__":
    asyncio.run(main())
