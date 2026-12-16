"""GPU-free Ray Serve LLM deployment for the affinity-alignment (placement) test.

Runs the unmodified Ray Serve LLM OpenAI app (build_openai_app -> OpenAiIngress ->
LLMServer replicas, routed by PrefixCacheAffinityRouter or Ray's default router) with
the engine swapped for rayserve_recording_engine.RecordingEngine via Ray's
RAYLLM_VLLM_ENGINE_CLS hook. Replicas get CPU-only placement bundles, and
CUDA_VISIBLE_DEVICES is empty, so no GPU is touched.

Also serves the recording log as a mock-backend audit endpoint, so
routeleak/location_attack.py and validate_fix.py work unchanged:

  python routeleak/rayserve_mock_app.py --router prefix --port 8610 --audit-port 8611
  python routeleak/validate_fix.py --router http://127.0.0.1:8610 \
      --backends http://127.0.0.1:8611 --model qwen --fields none,salt,image,chat_template_kwargs
"""
import argparse
import json
import os
import pathlib
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import ray
from ray import serve
from ray.serve.llm import LLMConfig, build_openai_app

HERE = pathlib.Path(__file__).resolve().parent


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--router", choices=["prefix", "default"], default="prefix")
    ap.add_argument("--replicas", type=int, default=2)
    ap.add_argument("--model", default="Qwen/Qwen2.5-1.5B-Instruct",
                    help="model_source; only its config/tokenizer metadata is read")
    ap.add_argument("--model-id", default="qwen")
    ap.add_argument("--match-rate-threshold", type=float, default=0.1)
    ap.add_argument("--delay", type=float, default=0.15,
                    help="simulated per-request service time (s)")
    ap.add_argument("--host", default="127.0.0.1")
    ap.add_argument("--port", type=int, default=8610)
    ap.add_argument("--audit-port", type=int, default=8611)
    a = ap.parse_args()

    from rayserve_recording_engine import audit_actor  # noqa: E402

    env = {
        "RAYLLM_VLLM_ENGINE_CLS": "rayserve_recording_engine.RecordingEngine",
        "REPLICASCOPE_MOCK_DELAY": str(a.delay),
        "CUDA_VISIBLE_DEVICES": "",
        "HF_HUB_OFFLINE": "1",
    }
    ray.init(num_cpus=8, num_gpus=0, include_dashboard=False,
             namespace="replicascope",
             runtime_env={"env_vars": env, "working_dir": str(HERE),
                          "excludes": ["__pycache__"]})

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
        placement_group_config={"bundles": [{"CPU": 1, "GPU": 0}], "strategy": "PACK"},
        engine_kwargs={"enable_prefix_caching": True, "max_model_len": 8192},
    )

    serve.start(http_options={"host": a.host, "port": a.port})
    serve.run(build_openai_app({"llm_configs": [llm_config]}), blocking=False)
    audit = audit_actor()

    class H(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def _send(self, obj):
            b = json.dumps(obj).encode()
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(b)))
            self.end_headers()
            self.wfile.write(b)

        def do_GET(self):
            if self.path.startswith("/_audit/reset"):
                self._send({"reset": ray.get(audit.reset.remote()), "pod": "ray-serve"})
            elif self.path.startswith("/_audit"):
                self._send({"pod": "ray-serve", "requests": ray.get(audit.dump.remote())})
            else:
                self._send({"status": "ok", "router": a.router})

    print(f"READY router={a.router} replicas={a.replicas} "
          f"api=http://{a.host}:{a.port} audit=http://{a.host}:{a.audit_port} "
          f"t={time.strftime('%Y-%m-%dT%H:%M:%S')}", flush=True)
    ThreadingHTTPServer((a.host, a.audit_port), H).serve_forever()


if __name__ == "__main__":
    main()
