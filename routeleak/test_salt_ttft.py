"""Verify cache_salt bypass with TTFT measurement (not just cached_tokens report)."""
import asyncio
import json
import time
import httpx


async def timed_request(c, url, model, prompt, salt):
    body = {"model": model, "prompt": prompt, "max_tokens": 1,
            "temperature": 0, "stream": True, "stream_options": {"include_usage": True}}
    if salt is not None:
        body["cache_salt"] = salt
    t0 = time.perf_counter()
    first = None
    cached = None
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
        (await c.post(f"{url}/flush_cache")).raise_for_status()

        # Warm up
        await timed_request(c, url, model, "warmup " * 10, None)

        (await c.post(f"{url}/flush_cache")).raise_for_status()

        for label, salt in [
            ("salt_A 1st", "tenant_A"),
            ("salt_A 2nd", "tenant_A"),
            ("salt_B 1st", "tenant_B"),
            ("no_salt   ", None),
        ]:
            t, cached = await timed_request(c, url, model, prompt, salt)
            print(f"{label}  ttft={t*1000:7.2f}ms  cached={cached}")


if __name__ == "__main__":
    asyncio.run(check())
