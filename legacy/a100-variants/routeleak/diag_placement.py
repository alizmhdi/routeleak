"""Diagnostic: send one fresh document through the router, then query every
replica directly to see which one cached it. Uses /flush_cache between checks.
Direct replica access is operator-side ground truth, not an attacker capability.
"""
import argparse
import asyncio
import os
import random

import httpx

from rq1_amplification import rand_doc, ttft


async def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", default="http://127.0.0.1:30000")
    ap.add_argument("--n", type=int, default=4)
    ap.add_argument("--checks", type=int, default=6)
    ap.add_argument("--model", default=os.environ.get("MODEL", "Qwen/Qwen2.5-0.5B-Instruct"))
    a = ap.parse_args()
    reps = [f"http://127.0.0.1:{30001 + i}" for i in range(a.n)]
    rng = random.Random()
    async with httpx.AsyncClient(timeout=120) as c:
        for k in range(a.checks):
            for u in reps:
                (await c.post(f"{u}/flush_cache")).raise_for_status()
            doc = rand_doc(rng, 1500)
            t, cached = await ttft(c, a.router, a.model, doc + " Secret: x", "victim")
            _, again = await ttft(c, a.router, a.model, doc + " Guess:", "attacker")
            per_rep = []
            for u in reps:
                _, cr = await ttft(c, u, a.model, doc + " Probe:", "operator")
                per_rep.append(cr)
            print(f"check {k}: victim cached={cached} router-probe cached={again} "
                  f"direct per-replica cached={per_rep}")


if __name__ == "__main__":
    asyncio.run(main())
