**Where:** public GitHub issue at https://github.com/smg-project/smg/issues/new (SMG has no `SECURITY.md`)
**Title:** Cache-aware routing co-locates chat requests that differ only in images or `chat_template_kwargs`

---

### Summary

Since #2435, cache-aware affinity is keyed under the request's cache partition
(`cache_salt`, `extra_key`, LoRA). That works well. Two other fields also change what
the engine computes, but they reach neither the partition nor the routing text:

- **image (and other non-text) content parts:** `MessageContent::append_text_to`
  keeps only text parts;
- **`chat_template_kwargs`.**

As a result, two chat requests with the same text but a different image, or
different template kwargs, are routed as if they shared a prefix. The router credits
reuse that the engine cannot provide, because the rendered prompts or multimodal
inputs differ. Within one partition, this also lets a client steer its request onto
the worker serving another request with the same text.

### Evidence

We built SMG at `96f8bd0` (openai-protocol 1.14.0) and ran it against two recording
backends. For each field, we sent a first request on a fresh text prefix, then a
second request with the same text but a different value of that field. We recorded
how often the second request landed on the first one's worker, over 5 seeds × 60
prefixes:

| Field varied | Stock `96f8bd0` | Patched (below) |
|---|---|---|
| none (identical request) | 1.000 | 1.000 |
| image content | **1.000** | 0.557 [0.477, 0.636] |
| `chat_template_kwargs` | **1.000** | 0.510 [0.447, 0.573] |
| `cache_salt` / `extra_key` / LoRA | ≈0.5, already partitioned | ≈0.5 |

The value 0.5 is uniform placement over two workers. A rerun with fresh prefixes and
shuffled probe order gave patched values of 0.487 and 0.467.

On current `main` (`7d2bfcb`), from reading the source rather than re-running:
- `CacheNamespace::derive` (`model_gateway/src/policies/cache_namespace.rs:83-93`)
  still hashes only `cache_salt`, `extra_key` and `lora_path`;
- `ChatCompletionRequest::cache_partition` (`crates/protocols/src/chat.rs:1255`)
  fills only those fields;
- routing text still skips non-text parts (`chat.rs:325-348`).

So the HTTP router path (`routers/http/router.rs:583`) appears unchanged.

### Suggested fix

Fold a digest of the non-text content parts and of `chat_template_kwargs` into the
cache partition, for example as a `nontext_digest` field, so the namespace marker is
**prepended** to the routing key.

Appending the digest to the routing *text* does not work. Prefix matching then still
finds the long shared text prefix, and in our first attempt the real binary kept
co-locating at 1.00. Plain-text requests with no kwargs get no digest, so ordinary
reuse is unaffected: identical requests stay at 1.00.

We have a patch against `96f8bd0`, including the unit test
`nontext_digest_splits_images_and_template_kwargs_keeping_text_prefix`. We are happy
to rebase it on `main` and open a PR if this approach suits you.
