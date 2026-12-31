# What's new in SHS-Code 4.5.0

**2026-12-31** · [Release notes](RELEASE-NOTES.md) · [Changelog](changelog/CHANGELOG.md)

## Source updates since the packaged build

The sections below describe 4.5.0. In the current source, the GUI can also stream a Chromium screencast with a snapshot fallback, expand or pause the preview, and animate the bundled portrait with nine activity states. Agent includes in-chat search, keyboard message actions and next-turn provider, model and thinking overrides. Pipeline approvals, optional terminal reconnection, binary versions and folder moves are covered in the [GUI guide](docs/GUI_GUIDE.md). See the [test report](TEST-REPORT.md) for source-only benchmarks and remaining gaps; these updates are not in the preserved binaries.

Source also supports expiring [read-only file links](docs/GUI_GUIDE.md#share-a-saved-snapshot), a pinned Obscura runtime, [provider probes](docs/PROVIDERS.md#reproduce-the-provider-matrix), an optional embedded desktop window and unsigned native installer targets. See [build instructions](README.md#build-the-desktop-gui) before packaging.

## Working in a project

- Manage named provider profiles, masked credentials, models, thinking levels and token limits. Override a provider for a CLI task without switching the saved default.
- Select a workspace, open tasks and resume a session in Agent. Edit text with conflict checks, review the last 20 snapshots per path and drag files into existing directories on the same filesystem.
- Keep a Linux shell open across panel changes, interrupt a command or start a new shell. The one-command fallback remains available. The terminal runs with the server's permissions, not inside a separate sandbox.
- Watch role output as the multi-agent pipeline progresses. Review stage results, stop the run or open a Plan-mode debug draft with the original goal and evidence. Opening a draft does not send it.

## GUI and visual activity

- Opt into periodic viewport frames while the agent browser is active. These are bounded snapshots, not a recording. Obscura needs a compatible configured runtime; local browser checks used Chromium.
- Show or hide the bundled SHS-Agent portrait. Navigate panels by keyboard with visible focus, reduced-motion support and a compact layout on narrow screens.
- Review changes before a repository's first commit, see individual QA failures and GitHub errors, and use the Help legend to interpret additions and removals in a diff.

## Desktop and Android

The desktop launcher serves `/gui` on loopback and opens your system browser. The native Windows and macOS packaging commands support signing and verification on their respective hosts. Android uses a Compose interface and Python bridge for provider selection, sessions, approvals, terminal commands and activity. See the [build matrix](RELEASE-NOTES.md) for what was actually built and tested.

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

- `tests/test_responses_slice10.py` covers native tool round trips, streamed text and calls, Astra routing, endpoint detection and reuse, request-error classification, incomplete or invalid Responses payloads, and explicit Chat endpoint behavior.
- `scripts/slice10_bench.py` provides local medians for warm context estimates, compaction trimming, read/write tool dispatch, first streamed text, complete replies, and connection reuse. It uses an in-process fixture server and does not call a vendor API.

## Honest limits

- A provider must implement the Responses API for `/responses` requests to work. Automatic selection is compatibility logic, not a guarantee that an arbitrary OpenAI-compatible service supports the protocol.
- There is no verified live vendor matrix. Provider authentication, model availability, quotas, rate limits, and vendor-specific event behavior still require environment-specific testing.
- The benchmark script reports local medians, not a universal speedup percentage. Results vary with hardware, event-loop scheduling, provider latency, model behavior, and tool mix.
- Read-only classification is intentionally conservative. Writes, shell commands, agent delegation, interactive approval, and dependent calls are not treated as safe parallel work.
- The Responses path preserves the existing Chat-shaped internal contract; it is not a new public conversation schema or a replacement for Chat Completions.
- No cross-platform latency, memory, battery, native-device, or production-release certification is included.

See [`TRANSFORM-CHECKLIST.md`](TRANSFORM-CHECKLIST.md) for the current transformation requirement counts and evidence boundary.
