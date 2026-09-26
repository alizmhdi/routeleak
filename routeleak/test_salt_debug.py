"""Debug: verify cache_salt reaches the engine and affects cache behavior."""
import asyncio
import json
import httpx


async def check():
    url = "http://127.0.0.1:30001"
    model = "Qwen/Qwen2.5-0.5B-Instruct"
    prompt = "The quick brown fox jumps over the lazy dog. " * 100 + " Test:"

    async with httpx.AsyncClient(timeout=60) as c:
        (await c.post(f"{url}/flush_cache")).raise_for_status()

        # Test 1: send with salt_A via generate endpoint (not OpenAI compat)
        print("--- Testing /generate endpoint ---")
        for label, salt in [
            ("salt_A 1st", "tenant_A"),
            ("salt_A 2nd", "tenant_A"),
            ("salt_B 1st", "tenant_B"),
        ]:
            body = {"text": prompt, "sampling_params": {"max_new_tokens": 1, "temperature": 0},
                    "cache_salt": salt}
            r = (await c.post(f"{url}/generate", json=body)).json()
            meta = r.get("meta_info", {})
            cached = meta.get("cached_tokens", meta.get("prefix_cache_hit"))
            print(f"  {label:15s}  cached={cached}  meta_keys={list(meta.keys())}")

        print()
        (await c.post(f"{url}/flush_cache")).raise_for_status()

        # Test 2: send via /v1/completions but check the full response
        print("--- Testing /v1/completions with full response ---")
        for label, salt in [
            ("salt_A 1st", "tenant_A"),
            ("salt_A 2nd", "tenant_A"),
            ("salt_B 1st", "tenant_B"),
        ]:
            body = {"model": model, "prompt": prompt, "max_tokens": 1,
                    "temperature": 0, "stream": False}
            if salt:
                body["cache_salt"] = salt
            r = (await c.post(f"{url}/v1/completions", json=body)).json()
            u = r.get("usage", {})
            ptd = u.get("prompt_tokens_details") or {}
            cached = ptd.get("cached_tokens")
            print(f"  {label:15s}  cached={cached}  usage={json.dumps(u)}")


if __name__ == "__main__":
    asyncio.run(check())
