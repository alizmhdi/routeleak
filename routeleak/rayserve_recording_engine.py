"""Recording stub engine for the GPU-free Ray Serve LLM affinity-alignment test.

Ray Serve LLM's LLMServer loads its engine class from the RAYLLM_VLLM_ENGINE_CLS
environment variable (Ray's documented test/patch hook). Pointing it here keeps the
real OpenAI ingress, the real LLMServer deployment and the real
PrefixCacheAffinityRouter, and replaces only vLLM with a stub that records, for every
request it receives:

  pod          the Serve replica that served it (operator-side ground truth)
  cache_salt   whether the salt survived ingress parsing (__MISSING__ if not)
  prompt_sha   a hash of the prompt text, computed exactly like
               aibrix/mock_backend.py so routeleak/location_attack.py can match
               victim and attacker requests across both harnesses

Records go to one named Ray actor; rayserve_mock_app.py serves them over HTTP at
/_audit and /_audit/reset, the contract location_attack.py expects from a mock
backend. A black-box attacker cannot read this log.
"""
import asyncio
import hashlib
import os
import time

import ray
from ray import serve
from ray.llm._internal.serve.core.configs.openai_api_models import (
    ChatCompletionResponse,
    CompletionResponse,
)
from ray.llm._internal.serve.core.engine.protocol import LLMEngine
from vllm.entrypoints.openai.protocol import (
    ChatCompletionResponseChoice,
    ChatMessage,
    CompletionResponseChoice,
    UsageInfo,
)

AUDIT_ACTOR = "replicascope_audit"
AUDIT_NAMESPACE = "replicascope"
# Simulated service time, so concurrent priming creates queue pressure the way a
# real engine does. Read inside the replica process.
DELAY_ENV = "REPLICASCOPE_MOCK_DELAY"


@ray.remote(num_cpus=0)
class AuditLog:
    def __init__(self):
        self.rows = []

    def add(self, row):
        self.rows.append(row)

    def dump(self):
        return list(self.rows)

    def reset(self):
        self.rows.clear()
        return True


def audit_actor():
    return AuditLog.options(name=AUDIT_ACTOR, namespace=AUDIT_NAMESPACE,
                            get_if_exists=True, lifetime="detached").remote()


def _text_of(request):
    """Prompt text as aibrix/mock_backend.py computes it (text parts only)."""
    msgs = getattr(request, "messages", None)
    if isinstance(msgs, list):
        parts = []
        for m in msgs:
            if not isinstance(m, dict):
                m = m.model_dump() if hasattr(m, "model_dump") else {}
            c = m.get("content")
            if isinstance(c, str):
                parts.append(c)
            elif isinstance(c, list):
                parts.extend(p.get("text", "") for p in c
                             if isinstance(p, dict) and p.get("type") == "text")
        return " ".join(parts), True
    prompt = getattr(request, "prompt", "")
    return (prompt if isinstance(prompt, str) else str(prompt)), False


class RecordingEngine(LLMEngine):
    def __init__(self, llm_config):
        self._llm_config = llm_config
        self._audit = None
        self._delay = float(os.environ.get(DELAY_ENV, "0"))

    async def start(self):
        self._audit = audit_actor()

    async def resolve_lora(self, lora_model):
        return None

    async def reset_prefix_cache(self):
        return None

    async def _record(self, request, path):
        txt, is_chat = _text_of(request)
        ph = hashlib.sha1(txt.encode("utf-8", "replace")).hexdigest()[:10] if txt else "none"
        salt = getattr(request, "cache_salt", None)
        row = {
            "pod": serve.get_replica_context().replica_id.unique_id,
            "path": path,
            "cache_salt": "__MISSING__" if salt is None else salt,
            "prompt_sha": ph,
            "chat_template_kwargs": getattr(request, "chat_template_kwargs", None),
            "t": time.time(),
        }
        await self._audit.add.remote(row)
        if self._delay:
            await asyncio.sleep(self._delay)
        return txt, is_chat

    async def chat(self, request):
        txt, _ = await self._record(request, "/v1/chat/completions")
        n = len(txt.split())
        yield ChatCompletionResponse(
            model=request.model,
            choices=[ChatCompletionResponseChoice(
                index=0, message=ChatMessage(role="assistant", content="ok"),
                finish_reason="stop")],
            usage=UsageInfo(prompt_tokens=n, completion_tokens=1, total_tokens=n + 1))

    async def completions(self, request):
        txt, _ = await self._record(request, "/v1/completions")
        n = len(txt.split())
        yield CompletionResponse(
            model=request.model,
            choices=[CompletionResponseChoice(index=0, text="ok", finish_reason="stop")],
            usage=UsageInfo(prompt_tokens=n, completion_tokens=1, total_tokens=n + 1))

    async def embeddings(self, request):
        raise NotImplementedError("not used by the affinity test")
        yield  # pragma: no cover

    async def transcriptions(self, request):
        raise NotImplementedError("not used by the affinity test")
        yield  # pragma: no cover

    async def check_health(self):
        return None
