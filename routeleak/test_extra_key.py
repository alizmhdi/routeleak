"""Test both extra_key and cache_salt to see which reaches the radix cache."""
import asyncio
import json
import time
import httpx


async def timed_req(c, url, model, prompt, extra_fields=None):
    body = {"model": model, "prompt": prompt, "max_tokens": 1,
            "temperature": 0, "stream": True, "stream_options": {"include_usage": True}}
    if extra_fields:
        body.update(extra_fields)
    t0 = time.perf_counter()
    first = cached = None
    async with c.stream("POST", f"{url}/v1/completions", json=body) as r:
        r.raise_for_status()
        async for line in r.aiter_lines():
            if not line.startswith("data:") or line.strip() == "data: [DONE]":
                continue
            if first is None:
                first = time.perf_counter() - t0
            usage = json.loads(line[5:]).get("usage")
            if usage:
                cached = (usage.get("prompt_tokens_details") or {}).get("cached_tokens")
    return first, cached


async def check():
    url = "http://127.0.0.1:30001"
    model = "Qwen/Qwen2.5-0.5B-Instruct"
    prompt = "The quick brown fox jumps over the lazy dog. " * 300 + " Test:"

    async with httpx.AsyncClient(timeout=60) as c:
        # Test 1: extra_key field
        print("=== Test: extra_key field ===")
        (await c.post(f"{url}/flush_cache")).raise_for_status()
        for label, fields in [
            ("keyA 1st", {"extra_key": "keyA"}),
            ("keyA 2nd", {"extra_key": "keyA"}),
            ("keyB 1st", {"extra_key": "keyB"}),
        ]:
            t, cached = await timed_req(c, url, model, prompt, fields)
            print(f"  {label:12s}  ttft={t*1000:7.2f}ms  cached={cached}")

        # Test 2: cache_salt field
        print("=== Test: cache_salt field ===")
        (await c.post(f"{url}/flush_cache")).raise_for_status()
        for label, fields in [
            ("saltA 1st", {"cache_salt": "saltA"}),
            ("saltA 2nd", {"cache_salt": "saltA"}),
            ("saltB 1st", {"cache_salt": "saltB"}),
        ]:
            t, cached = await timed_req(c, url, model, prompt, fields)
            print(f"  {label:12s}  ttft={t*1000:7.2f}ms  cached={cached}")

        # Test 3: generate endpoint with extra_key
        print("=== Test: /generate with extra_key ===")
        (await c.post(f"{url}/flush_cache")).raise_for_status()
        for label, ek in [("keyA 1st", "keyA"), ("keyA 2nd", "keyA"), ("keyB 1st", "keyB")]:
            body = {"text": prompt, "sampling_params": {"max_new_tokens": 1, "temperature": 0},
                    "extra_key": ek}
            t0 = time.perf_counter()
            r = (await c.post(f"{url}/generate", json=body)).json()
            t = time.perf_counter() - t0
            cached = r.get("meta_info", {}).get("cached_tokens")
            print(f"  {label:12s}  ttft={t*1000:7.2f}ms  cached={cached}")


if __name__ == "__main__":
    asyncio.run(check())
