"""Quick test: does cache_salt actually isolate the engine's radix cache?"""
import asyncio
import json
import httpx


async def check():
    url = "http://127.0.0.1:30001"
    model = "Qwen/Qwen2.5-0.5B-Instruct"
    prompt = "The quick brown fox jumps over the lazy dog. " * 100 + " Test:"

    async with httpx.AsyncClient(timeout=60) as c:
        (await c.post(f"{url}/flush_cache")).raise_for_status()

        for label, salt in [
            ("salt_A 1st", "tenant_A"),
            ("salt_A 2nd", "tenant_A"),
            ("salt_B 1st", "tenant_B"),
            ("no_salt",    None),
        ]:
            body = {"model": model, "prompt": prompt, "max_tokens": 1,
                    "temperature": 0, "stream": False}
            if salt is not None:
                body["cache_salt"] = salt
            r = (await c.post(f"{url}/v1/completions", json=body)).json()
            u = r.get("usage", {})
            ptd = u.get("prompt_tokens_details") or {}
            cached = ptd.get("cached_tokens")
            print(f"{label:15s}  cached_tokens={cached}")


if __name__ == "__main__":
    asyncio.run(check())
