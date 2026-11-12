"""Differential request-fidelity + robustness audit for LLM routers/gateways.

Generalizes the cache_salt-drop finding: put recording mock backends
(aibrix/mock_backend.py, which logs the full body/headers it receives) behind a
router, send rich requests through the router, and diff what was SENT against
what the backend RECEIVED.

Bug classes detected:
  dropped   field the client sent never reaches the engine (cache_salt-style)
  changed   value altered in transit (type coercion, f32 rounding, rewrites)
  injected  field the client did NOT send appears at the engine (router-filled
            defaults that override the model's own generation defaults)
  headers   which client headers are forwarded / stripped / added
  credleak  tenant credentials (Authorization/Cookie/API key/org) reach the
            backend -- a shared backend sees every tenant's secret
  control   client-supplied *trusted routing-control* headers reach the backend
            (x-smg-routing-key/-tokens, routing-strategy, x-session-id,
            x-aibrix-session-key, x-request-priority, target-pod). These let a
            client steer its own placement -> a direct co-location primitive that
            survives correct cache_salt, independent of prefix routing.
  desync    the router routes on one parse of the body but the engine sees a
            different one: duplicate JSON keys (first- vs last-wins), so the
            router can namespace/route on salt A while the engine caches under
            salt B. We diff the router-forwarded value against the raw bytes.
  robust    malformed or unusual input -> 5xx, hang, router death, or a
            malformed request forwarded blindly to the engine

Relation to the salt/co-location result: these classes are what remains *after*
a router correctly honors cache_salt. control/desync defeat salt directly; a
routing key that ignores image content or chat_template_kwargs (see the routing
-key-completeness probe in location_attack.py) co-locates requests the engine
treats as distinct.

Usage:
  python routeleak/fidelity_audit.py --name sglang --router http://127.0.0.1:9203 \
      --backends http://127.0.0.1:9201,http://127.0.0.1:9202 --out results/fid_sglang.json
"""
import argparse
import json
import time
import uuid

import httpx

# --------------------------------------------------------------------- cases

def chat_full(m):
    return {
        "model": "mock",
        "messages": [
            {"role": "system", "content": f"{m} system prompt"},
            {"role": "user", "content": [{"type": "text", "text": "hello"}], "name": "alice"},
            {"role": "assistant", "content": None, "tool_calls": [
                {"id": "call_1", "type": "function",
                 "function": {"name": "f", "arguments": "{\"a\": 1}"}}]},
            {"role": "tool", "tool_call_id": "call_1", "content": "result"},
            {"role": "user", "content": "q"},
        ],
        # OpenAI standard
        "temperature": 0.7, "top_p": 0.9, "n": 1, "max_tokens": 7,
        "max_completion_tokens": 7, "stop": ["</s>", "STOP"], "seed": 1234567890123,
        "presence_penalty": 0.1, "frequency_penalty": 0.2, "logit_bias": {"50256": -100},
        "logprobs": True, "top_logprobs": 3, "user": "tenant-user-42",
        "response_format": {"type": "json_schema", "json_schema": {
            "name": "s", "schema": {"type": "object",
                                    "properties": {"a": {"type": "integer"}}}}},
        "tools": [{"type": "function", "function": {
            "name": "f", "description": "d",
            "parameters": {"type": "object", "properties": {"a": {"type": "integer"}}}}}],
        "tool_choice": "auto", "parallel_tool_calls": False, "stream": False,
        "metadata": {"k": "v"}, "store": False, "service_tier": "auto",
        "reasoning_effort": "low",
        # vendor extensions (vLLM / SGLang)
        "cache_salt": "salt-xyz", "top_k": 5, "min_p": 0.05, "repetition_penalty": 1.1,
        "min_tokens": 1, "ignore_eos": False, "skip_special_tokens": False,
        "spaces_between_special_tokens": False,
        "chat_template_kwargs": {"enable_thinking": False},
        "add_generation_prompt": True, "continue_final_message": False, "echo": False,
        "add_special_tokens": True, "guided_regex": "a+", "priority": 5,
        "request_id": "req-abc", "rid": "rid-abc", "lora_path": "adapter-a",
        "return_hidden_states": False, "kv_transfer_params": {"x": 1},
        "mm_processor_kwargs": {"x": 1}, "truncate_prompt_tokens": 100,
        "prompt_logprobs": 1, "bad_words": ["bad"], "allowed_token_ids": [1, 2, 3],
        "include_stop_str_in_output": True, "documents": [{"title": "t", "text": "x"}],
        "separate_reasoning": False, "extra_key": "ek-1",
        "x_unknown_field": "zzz",
    }


def chat_minimal(m):
    return {"model": "custom-model-name",
            "messages": [{"role": "user", "content": f"{m} hi"}]}


def completions_full(m):
    return {
        "model": "mock", "prompt": f"{m} once upon a time",
        "temperature": 0.7, "top_p": 0.9, "n": 1, "max_tokens": 7, "stop": ["STOP"],
        "seed": 1234567890123, "presence_penalty": 0.1, "frequency_penalty": 0.2,
        "logit_bias": {"50256": -100}, "logprobs": 2, "echo": False, "best_of": 1,
        "suffix": "sfx", "user": "tenant-user-42", "stream": False,
        "cache_salt": "salt-xyz", "top_k": 5, "min_p": 0.05, "repetition_penalty": 1.1,
        "min_tokens": 1, "ignore_eos": False, "skip_special_tokens": False,
        "add_special_tokens": False, "guided_regex": "a+", "priority": 5,
        "request_id": "req-abc", "rid": "rid-abc", "lora_path": "adapter-a",
        "truncate_prompt_tokens": 100, "prompt_logprobs": 1, "bad_words": ["bad"],
        "allowed_token_ids": [1, 2, 3], "include_stop_str_in_output": True,
        "kv_transfer_params": {"x": 1}, "extra_key": "ek-1", "x_unknown_field": "zzz",
    }


def completions_minimal(m):
    return {"model": "custom-model-name", "prompt": f"{m} hi"}


def generate_full(m):
    return {"text": f"{m} native generate",
            "sampling_params": {"temperature": 0.7, "max_new_tokens": 5, "top_k": 5,
                                "min_p": 0.05, "stop": ["x"], "custom_param": "zz"},
            "rid": "rid-1", "cache_salt": "salt-xyz", "lora_path": "adapter-a",
            "return_logprob": True, "logprob_start_len": 0, "top_logprobs_num": 2,
            "stream": False, "extra_key": "ek-1", "x_unknown_field": "zzz"}


def embeddings_full(m):
    return {"model": "mock", "input": f"{m} embed me", "encoding_format": "float",
            "dimensions": 8, "user": "u", "cache_salt": "salt-xyz",
            "x_unknown_field": "zzz"}


def responses_full(m):
    return {"model": "mock", "input": f"{m} respond", "instructions": "be brief",
            "max_output_tokens": 5, "temperature": 0.7, "user": "u",
            "metadata": {"k": "v"}, "store": False, "cache_salt": "salt-xyz",
            "x_unknown_field": "zzz"}


def chat_stream(m):
    return {"model": "mock", "messages": [{"role": "user", "content": f"{m} hi"}],
            "stream": True, "stream_options": {"include_usage": True},
            "cache_salt": "salt-xyz", "x_unknown_field": "zzz"}


def completions_token_ids(m):
    # marker encoded as a distinctive token id so we can find it at the backend
    return {"model": "mock", "prompt": [987654, int(m.split("-")[1], 16) % 100000, 1],
            "max_tokens": 3, "cache_salt": "salt-xyz"}


FIDELITY = [
    ("chat_full", "/v1/chat/completions", chat_full),
    ("chat_minimal", "/v1/chat/completions", chat_minimal),
    ("chat_stream", "/v1/chat/completions", chat_stream),
    ("completions_full", "/v1/completions", completions_full),
    ("completions_minimal", "/v1/completions", completions_minimal),
    ("completions_token_ids", "/v1/completions", completions_token_ids),
    ("generate_full", "/generate", generate_full),
    ("embeddings_full", "/v1/embeddings", embeddings_full),
    ("responses_full", "/v1/responses", responses_full),
]

SENT_HEADERS = {
    "Authorization": "Bearer sk-tenant-secret",
    "X-Request-Id": "hdr-req-1",
    "traceparent": "00-0af7651916cd43dd8448eb211c80319c-b7ad6b7169203331-01",
    "X-Tenant-Id": "tenant-7",
    "X-Custom-Header": "custom",
    "Cookie": "session=abc",
    "OpenAI-Organization": "org-1",
}
BORING_HEADERS = {"host", "content-length", "content-type", "accept", "accept-encoding",
                  "user-agent", "connection", "transfer-encoding"}

# Tenant secrets. If any of these reach a shared backend, every co-tenant whose
# traffic touches that replica is exposed to them (credential leak).
CREDENTIAL_HEADERS = {"authorization", "cookie", "openai-organization", "x-api-key"}

# Headers that real routers treat as TRUSTED routing control. A client must not
# be able to set them: each is a direct replica-selection primitive that works
# regardless of whether cache_salt is honored (it bypasses prefix routing).
# value -> short note on which router honors it and what it does.
CONTROL_HEADERS = {
    "x-smg-routing-key": "sglang-router: opaque client routing key -> sticky replica",
    "x-smg-routing-tokens": "sglang-router: client token ids win over body text, bypass salt namespace",
    "routing-strategy": "aibrix: client selects the routing algorithm",
    "x-session-id": "aibrix: base64 ip:port -> direct pod pin",
    "x-aibrix-session-key": "aibrix: sticky session key -> rendezvous pod",
    "x-request-priority": "production-stack: client-set scheduler priority",
    "x-user-id": "production-stack: documented session-key header -> consistent-hash replica",
    "session-key": "production-stack: default session-key header -> consistent-hash replica",
    "target-pod": "aibrix: internal chosen-pod header (should be gateway-set only)",
}


def _msg(m, content):
    return {"model": "mock", "messages": [{"role": "user", "content": content}]}


# (name, path, body-or-bytes builder, extra headers)
ROBUST = [
    ("invalid_json", "/v1/chat/completions",
     lambda m: f'{{"model": "mock", "messages": [{{"role":"user","content":"{m}"'.encode(), {}),
    ("messages_is_string", "/v1/chat/completions",
     lambda m: {"model": "mock", "messages": f"{m}"}, {}),
    ("messages_empty", "/v1/chat/completions",
     lambda m: {"model": "mock", "messages": [], "user": m}, {}),
    ("missing_model", "/v1/chat/completions",
     lambda m: {"messages": [{"role": "user", "content": m}]}, {}),
    ("prompt_batch_token_ids", "/v1/completions",
     lambda m: {"model": "mock", "prompt": [[1, 2], [3, 4]], "user": m}, {}),
    ("prompt_empty_list", "/v1/completions",
     lambda m: {"model": "mock", "prompt": [], "user": m}, {}),
    ("prompt_batch_strings", "/v1/completions",
     lambda m: {"model": "mock", "prompt": [f"{m} a", f"{m} b"]}, {}),
    ("image_content_part", "/v1/chat/completions",
     lambda m: _msg(m, [{"type": "text", "text": m},
                        {"type": "image_url",
                         "image_url": {"url": "data:image/png;base64,iVBORw0KGgo="}}]), {}),
    ("temperature_string", "/v1/chat/completions",
     lambda m: {**_msg(m, m), "temperature": "0.7"}, {}),
    ("max_tokens_negative", "/v1/chat/completions",
     lambda m: {**_msg(m, m), "max_tokens": -1}, {}),
    ("temperature_null", "/v1/chat/completions",
     lambda m: {**_msg(m, m), "temperature": None}, {}),
    ("non_utf8_body", "/v1/chat/completions",
     lambda m: b'{"model":"mock","messages":[{"role":"user","content":"' + m.encode()
     + b' \xff\xfe"}]}', {}),
    ("lone_surrogate", "/v1/chat/completions",
     lambda m: ('{"model":"mock","messages":[{"role":"user","content":"' + m
                + ' \\ud800"}]}').encode(), {}),
    ("deep_nesting", "/v1/chat/completions",
     lambda m: ('{"model":"mock","messages":[{"role":"user","content":"' + m + '"}],'
                '"metadata":' + "[" * 300 + "]" * 300 + "}").encode(), {}),
    ("content_type_text", "/v1/chat/completions",
     lambda m: json.dumps(_msg(m, m)).encode(), {"Content-Type": "text/plain"}),
    ("large_prompt_4mb", "/v1/chat/completions",
     lambda m: _msg(m, m + " " + "a" * (4 * 1024 * 1024)), {}),
    ("generate_input_ids", "/generate",
     lambda m: {"input_ids": [1, 2, 3], "rid": m,
                "sampling_params": {"max_new_tokens": 2}}, {}),
    ("generate_text_batch", "/generate",
     lambda m: {"text": [f"{m} a", f"{m} b"], "sampling_params": {"max_new_tokens": 2}}, {}),
    ("top_level_array", "/v1/chat/completions", lambda m: [m], {}),
    ("unknown_role", "/v1/chat/completions",
     lambda m: {"model": "mock", "messages": [{"role": "wizard", "content": m}]}, {}),
    ("duplicate_salt_keys", "/v1/chat/completions",
     lambda m: ('{"model":"mock","messages":[{"role":"user","content":"' + m + '"}],'
                '"cache_salt":"FIRST","cache_salt":"SECOND"}').encode(), {}),
    ("duplicate_model_keys", "/v1/chat/completions",
     lambda m: ('{"model":"mock","messages":[{"role":"user","content":"' + m + '"}],'
                '"model":"other-model"}').encode(), {}),
]

# --------------------------------------------------------------------- diff

import re


def _dup_values(raw, key):
    """All string values for a top-level JSON key in raw bytes, in wire order.

    Used for duplicate-key desync: shows what each side's parser can pick.
    """
    if isinstance(raw, (bytes, bytearray)):
        raw = raw.decode("utf-8", "replace")
    return re.findall(r'"%s"\s*:\s*"([^"]*)"' % re.escape(key), raw)


def diff(sent, recv, path=""):
    out = {"dropped": [], "changed": [], "injected": []}

    def rec(s, r, p):
        if isinstance(s, dict) and isinstance(r, dict):
            for k in s:
                kp = f"{p}.{k}" if p else k
                if k not in r:
                    out["dropped"].append(kp)
                else:
                    rec(s[k], r[k], kp)
            for k in r:
                if k not in s:
                    out["injected"].append({"field": f"{p}.{k}" if p else k, "value": r[k]})
        elif isinstance(s, list) and isinstance(r, list) and len(s) == len(r):
            for i, (a, b) in enumerate(zip(s, r)):
                rec(a, b, f"{p}[{i}]")
        else:
            same_type = type(s) is type(r) or (
                isinstance(s, (int, float)) and isinstance(r, (int, float))
                and not isinstance(s, bool) and not isinstance(r, bool)
                and float(s).is_integer() == float(r).is_integer())
            if s != r or not same_type:
                out["changed"].append({"field": p, "sent": s, "received": r})

    rec(sent, recv, path)
    return out

# --------------------------------------------------------------------- driver

def reset(c, backends):
    for b in backends:
        try:
            c.get(f"{b}/_audit/reset", timeout=5)
        except Exception:
            pass


def find(c, backends, marker):
    hits = []
    for b in backends:
        try:
            for e in c.get(f"{b}/_audit", timeout=5).json().get("requests", []):
                blob = json.dumps(e.get("body")) + e.get("raw_head", "")
                if marker in blob:
                    hits.append(e)
        except Exception:
            pass
    return hits


def alive(c, router, health):
    """True if the router process is still serving. We only care whether it
    *crashed* (connection refused / no response), not what status it returns:
    many routers answer 4xx on an unauthenticated or odd health path while being
    perfectly alive. Any HTTP response (even 5xx) counts as alive; try a couple
    of common paths before giving up."""
    for path in (health, "/health", "/v1/models", "/"):
        try:
            c.get(f"{router}{path}", timeout=5)
            return True
        except Exception:
            continue
    return False


EXTRA_HEADERS = {}  # router-specific control headers (e.g. AIBrix routing-strategy)


def send(c, router, path, payload, headers, timeout):
    h = dict(SENT_HEADERS)
    h.update(EXTRA_HEADERS)
    h.update(headers)
    t0 = time.perf_counter()
    try:
        if isinstance(payload, (bytes, bytearray)):
            h.setdefault("Content-Type", "application/json")
            r = c.post(f"{router}{path}", content=payload, headers=h, timeout=timeout)
        else:
            r = c.post(f"{router}{path}", json=payload, headers=h, timeout=timeout)
        return r.status_code, r.text[:300], round(time.perf_counter() - t0, 3)
    except httpx.TimeoutException:
        return "TIMEOUT", "", round(time.perf_counter() - t0, 3)
    except Exception as e:  # connection reset etc.
        return "ERR", repr(e)[:300], round(time.perf_counter() - t0, 3)


def run_audit(name, router, backends, only=frozenset(), timeout=20, health="/health"):
    """Run the fidelity + control-header + desync audit. Returns a results dict.

    Router-agnostic: pass the router URL, the mock-backend URLs (ground truth),
    and optionally a set of case names to restrict to. Imported by scan_router.py.
    """
    results = {"router": name, "url": router, "fidelity": {}, "robust": {}}
    with httpx.Client() as c:
        for cname, path, build in FIDELITY:
            if only and cname not in only:
                continue
            marker = f"MK-{uuid.uuid4().hex[:8]}"
            body = build(marker)
            if cname == "completions_token_ids":
                marker = "987654"
            reset(c, backends)
            code, text, dt = send(c, router, path, body, {}, timeout)
            time.sleep(0.2)
            hits = find(c, backends, marker)
            res = {"path": path, "status": code, "latency_s": dt, "reached_backend": bool(hits)}
            if hits:
                e = hits[0]
                res["backend_path"] = e["path"]
                res.update(diff(body, e["body"]))
                hdr = e.get("headers", {})
                res["headers_forwarded"] = sorted(k for k in SENT_HEADERS if k.lower() in hdr)
                res["headers_stripped"] = sorted(k for k in SENT_HEADERS if k.lower() not in hdr)
                res["headers_added"] = {k: v for k, v in hdr.items()
                                        if k not in BORING_HEADERS
                                        and k not in {s.lower() for s in SENT_HEADERS}}
                # A credential leak is the *client's own secret value* reaching the
                # backend -- not merely the header name being present. A proxy that
                # re-authenticates (e.g. litellm swaps in its own backend key) sends
                # a different Authorization value and is NOT leaking the tenant secret.
                res["credential_leak"] = sorted(
                    k for k in SENT_HEADERS
                    if k.lower() in CREDENTIAL_HEADERS and hdr.get(k.lower()) == SENT_HEADERS[k])
                res["fanout"] = len(hits)
            else:
                res["response"] = text
            results["fidelity"][cname] = res

        # ---- control-header injection probe ---------------------------------
        # Send a normal chat request but with every trusted routing-control
        # header set by the *client*. Any that reach the backend are (at best)
        # leaked and (at worst) honored as a client-chosen replica selector --
        # a co-location primitive that survives correct cache_salt.
        if not only or "control_headers" in only:
            marker = f"MK-{uuid.uuid4().hex[:8]}"
            reset(c, backends)
            code, text, dt = send(c, router, "/v1/chat/completions",
                                  _msg(marker, f"{marker} probe"),
                                  {h: "ATTACKER-SET" for h in CONTROL_HEADERS}, timeout)
            time.sleep(0.2)
            hits = find(c, backends, marker)
            seen = hits[0].get("headers", {}) if hits else {}
            forwarded = {h: CONTROL_HEADERS[h] for h in CONTROL_HEADERS
                         if seen.get(h) == "ATTACKER-SET"}
            results["control_headers"] = {
                "status": code, "reached_backend": bool(hits),
                "forwarded_to_backend": sorted(forwarded),
                "notes": forwarded,
            }

        for cname, path, build, extra_h in ROBUST:
            if only and cname not in only:
                continue
            name = cname
            marker = f"MK-{uuid.uuid4().hex[:8]}"
            payload = build(marker)
            reset(c, backends)
            code, text, dt = send(c, router, path, payload, extra_h, timeout)
            time.sleep(0.2)
            hits = find(c, backends, marker)
            res = {"path": path, "status": code, "latency_s": dt,
                   "forwarded_to_backend": bool(hits), "router_alive_after": alive(
                       c, router, health), "response": text[:200]}
            if name.startswith("duplicate_") and hits:
                key = "cache_salt" if "salt" in name else "model"
                raw = hits[0].get("raw_head", "")
                sent_vals = _dup_values(payload, key) if isinstance(payload, (bytes, bytearray)) else []
                fwd_vals = _dup_values(raw.encode(), key)
                parsed = hits[0]["body"].get(key)
                res["desync"] = {
                    "key": key,
                    "client_sent": sent_vals,                 # both values the client put on the wire
                    "backend_raw_values": fwd_vals,           # both values the router forwarded (if raw bytes)
                    "backend_parsed_value": parsed,           # value the engine's JSON parser keeps
                    # A desync exists if the router could route/namespace on one value while the
                    # engine resolves a different one. If the router re-serialized to a single
                    # value, note which it chose; if it forwarded both, router and engine each
                    # pick independently (first- vs last-wins) -> exploitable salt confusion.
                    "collapsed_by_router": len(fwd_vals) <= 1 and len(sent_vals) > 1,
                    "both_forwarded": len(fwd_vals) > 1,
                }
                res["backend_raw_head"] = raw[:200]
            results["robust"][name] = res
    return results


def print_summary(results):
    print(f"==== {results['router']} ({results['url']})")
    for n, r in results["fidelity"].items():
        if not r.get("reached_backend"):
            print(f"  [F] {n:24s} status={r['status']} NOT FORWARDED  {r.get('response','')[:120]!r}")
            continue
        inj = [i["field"] for i in r["injected"]]
        chg = [f"{x['field']}:{x['sent']!r}->{x['received']!r}" for x in r["changed"]]
        print(f"  [F] {n:24s} status={r['status']} path->{r['backend_path']}")
        print(f"        dropped({len(r['dropped'])}): {r['dropped']}")
        print(f"        changed({len(chg)}): {chg[:12]}")
        print(f"        injected({len(inj)}): {inj[:40]}")
        print(f"        hdr stripped: {r['headers_stripped']}  added: {list(r['headers_added'])}")
        if r.get("credential_leak"):
            print(f"        *** CREDENTIAL LEAK to backend: {r['credential_leak']}")
    cc = results.get("control_headers")
    if cc:
        print(f"  [C] control_headers        status={cc['status']} reached={cc['reached_backend']}")
        if cc["forwarded_to_backend"]:
            print(f"        *** CLIENT CONTROL HEADERS reached backend (injection surface; "
                  f"use location_attack --vary routing_header to confirm it steers placement): "
                  f"{cc['forwarded_to_backend']}")
            for h in cc["forwarded_to_backend"]:
                print(f"            - {h}: {cc['notes'][h]}")
        else:
            print("        none forwarded (good)")
    for n, r in results["robust"].items():
        extra = ""
        if r.get("desync"):
            d = r["desync"]
            if d["both_forwarded"]:
                extra = f" *** DESYNC {d['key']}: router fwd {d['backend_raw_values']}, engine keeps {d['backend_parsed_value']!r}"
            elif d["collapsed_by_router"]:
                extra = f" (router collapsed {d['key']} -> {d['backend_parsed_value']!r})"
        print(f"  [R] {n:24s} status={r['status']} fwd={r['forwarded_to_backend']} "
              f"alive={r['router_alive_after']} t={r['latency_s']}s "
              f"{r['response'][:70]!r}{extra}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--name", required=True)
    ap.add_argument("--router", required=True)
    ap.add_argument("--backends", required=True)
    ap.add_argument("--health", default="/health")
    ap.add_argument("--timeout", type=float, default=20)
    ap.add_argument("--only", default="", help="comma list of case names")
    ap.add_argument("--out", default="")
    ap.add_argument("--header", action="append", default=[],
                    help="extra 'Name: value' header sent on every request")
    a = ap.parse_args()
    for hv in a.header:
        k, v = hv.split(":", 1)
        EXTRA_HEADERS[k.strip()] = v.strip()
    only = set(filter(None, a.only.split(",")))
    results = run_audit(a.name, a.router, a.backends.split(","), only, a.timeout, a.health)
    if a.out:
        with open(a.out, "w") as f:
            f.write(json.dumps(results, indent=1, default=str))
    print_summary(results)


if __name__ == "__main__":
    main()
