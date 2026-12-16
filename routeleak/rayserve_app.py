"""Launch an OpenAI-compatible Ray Serve LLM app for the ReplicaScope port.

Two router modes:
  --router prefix   -> PrefixCacheAffinityRouter (cache-aware; the system under test)
  --router default  -> Ray Serve's default router (PowerOfTwoChoices; baseline)

The app exposes /v1/completions and /v1/chat/completions on --port (default 8000).
vLLM reports usage.prompt_tokens_details.cached_tokens by default, so the existing
attacker TTFT / cache-hit probes work against this ingress unchanged.

Ray Serve hides individual replicas behind one ingress, so we test the router's
salt handling black-box through that ingress (see test_rayserve_salt.py): co-location
is exactly what PrefixCacheAffinityRouter does for us.
"""
import argparse

from ray import serve
from ray.serve.llm import LLMConfig, build_openai_app


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="Qwen/Qwen2.5-1.5B-Instruct")
    ap.add_argument("--model-id", default="qwen")
    ap.add_argument("--replicas", type=int, default=2)
    ap.add_argument("--num-gpus", type=float, default=1.0,
                    help="(reserved) ignored: Ray Serve LLM sizes GPUs from engine "
                         "parallelism; TP=1 => 1 GPU per replica")
    ap.add_argument("--router", choices=["prefix", "default"], default="prefix")
    ap.add_argument("--match-rate-threshold", type=float, default=0.1)
    ap.add_argument("--max-model-len", type=int, default=8192)
    ap.add_argument("--gpu-mem", type=float, default=0.45,
                    help="vLLM gpu_memory_utilization per replica")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8000)
    a = ap.parse_args()

    # Do NOT set ray_actor_options num_gpus: Ray Serve LLM reserves GPUs for the
    # vLLM engine from its parallelism (TP=1 -> 1 GPU/replica). Adding it here
    # double-reserves (CPU:1, GPU:2 per replica) and overflows a 2-GPU box.
    deployment_config = {
        "autoscaling_config": {"min_replicas": a.replicas, "max_replicas": a.replicas},
    }
    if a.router == "prefix":
        from ray.serve.llm.request_router import PrefixCacheAffinityRouter
        deployment_config["request_router_config"] = {
            "request_router_class": PrefixCacheAffinityRouter,
            "request_router_kwargs": {"match_rate_threshold": a.match_rate_threshold},
        }

    llm_config = LLMConfig(
        model_loading_config={"model_id": a.model_id, "model_source": a.model},
        deployment_config=deployment_config,
        engine_kwargs={
            "enable_prefix_caching": True,
            "max_model_len": a.max_model_len,
            "gpu_memory_utilization": a.gpu_mem,
        },
    )

    serve.start(http_options={"host": a.host, "port": a.port})
    app = build_openai_app({"llm_configs": [llm_config]})
    serve.run(app, blocking=True)


if __name__ == "__main__":
    main()
