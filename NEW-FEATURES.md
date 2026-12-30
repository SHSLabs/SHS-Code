# New Features — Transformation Slice 10

**Date:** 2026-12-31

Slice 10 focuses on the LLM provider boundary and the hot paths used by ordinary agent turns. It is an implementation slice, not a claim of complete provider or platform parity.

## Native Responses API

- OpenAI and universal clients can send requests using the native `/responses` wire format.
- Reasoning-capable model names and explicit reasoning levels are represented with Responses API fields rather than Chat Completions fields.
- Encrypted reasoning content is retained across a tool-call round trip when the provider returns it.
- Function calls are converted back into the existing Chat-shaped agent message, so the agent loop and tool execution contract remain unchanged.
- Streaming reconstructs text, refusal text, and interleaved function-call arguments from Responses events.
- Explicit endpoint paths select their protocol. Automatic mode can identify an endpoint mismatch, switch protocol when appropriate, and reuse the selected mode for later requests.
- Requests keep `store: false` and Responses function schemas are sent with `strict: false` to preserve the existing optional-parameter behavior.

## Speed and resource improvements

- Consecutive read-only tool calls can execute concurrently through the bounded tool DAG dispatcher.
- Mutating, dependent, interactive, and Plan-mode calls remain sequential; parallel execution is not applied indiscriminately.
- The universal HTTP client lazily creates and reuses an `aiohttp` session, allowing connection pooling across requests.
- Repeated token estimates use the warm cached estimate already maintained by the memory object.
- Compaction avoids splitting a parallel tool-call block and removes stale in-memory entries without rebuilding the entire message list.
- One-shot agent cleanup closes provider resources while long-lived universal clients can remain open for reuse.

## Verification assets

- `tests/test_responses_slice10.py` contains **19 parametrized regression cases** covering native tool round trips, streamed text and calls, endpoint detection and reuse, request-error classification, incomplete/invalid Responses payloads, and explicit Chat endpoint behavior.
- `scripts/slice10_bench.py` provides local medians for warm context estimates, compaction trimming, read/write tool dispatch, first streamed text, complete replies, and connection reuse. It uses an in-process fixture server and does not call a vendor API.

## Honest limits

- A provider must implement the Responses API for `/responses` requests to work. Automatic selection is compatibility logic, not a guarantee that an arbitrary OpenAI-compatible service supports the protocol.
- No live vendor matrix is claimed by this slice. Provider authentication, model availability, quotas, rate limits, and vendor-specific event behavior still require environment-specific testing.
- The benchmark script reports local medians, not a universal speedup percentage. Results vary with hardware, event-loop scheduling, provider latency, model behavior, and tool mix.
- Read-only classification is intentionally conservative. Writes, shell commands, agent delegation, interactive approval, and dependent calls are not treated as safe parallel work.
- The Responses path preserves the existing Chat-shaped internal contract; it is not a new public conversation schema or a replacement for Chat Completions.
- No cross-platform latency, memory, battery, native-device, or production-release certification is included.

See [`TRANSFORM-CHECKLIST.md`](TRANSFORM-CHECKLIST.md) for the current transformation requirement counts and evidence boundary.
