# SHS-Code Transformation Architecture

## 1. Slice 1 scope and non-negotiables

This document is an architecture plan, not an implementation. Slice 1 adds only this plan and `TRANSFORM-CHECKLIST.md`; it does not change runtime code, dependencies, branding, identity, builds, releases, or remote state.

The transformation must:

- Preserve all existing SHS-Code behavior, source identity, attribution, CLI contracts, server routes, configuration formats, session data, tools, skills, MCP, integrations, Android bridge, and desktop companion entry points.
- Add capabilities through stable adapters and shared contracts rather than forking the agent engine per UI.
- Keep the current evidence-first completion semantics: a visible success state must be backed by actual runtime state, tool results, verification, or an explicit partial/error state.
- Keep permissions, secrets, external integrations, browser access, shell execution, and platform automation behind explicit policy boundaries.
- Treat inspiration products as design inputs only. Do not copy proprietary code, visual assets, names, interaction text, or private behavior. Do not claim parity with a named product without a primary source and a testable acceptance criterion.
- Treat external research as unverified until a source, date, scope, and observed behavior are recorded.

## 2. Current architecture to preserve

SHS-Code already has a useful platform-neutral core:

```text
CLI / Web GUI / WebChat / Android bridge / desktop companions / channels
                              │
                       Server + event boundary
                              │
        Agent loop, planning, task DAG, Team103, permissions, recovery
                              │
       Tools, skills, MCP, browser, shell, editor, verification, memory
                              │
  Sessions/journal/checkpoints + project intelligence + provider/LLM layer
                              │
                    Local and remote model backends
```

Existing anchors that remain authoritative until superseded by verified code:

- Agent lifecycle and tool execution: `app/agent/`, `app/tool/`, `app/interaction.py`, `app/recovery.py`.
- Planning and orchestration: `app/planner.py`, `app/task_dag.py`, `app/agent/orchestrator.py`, `app/team103/`.
- Provider/model layer: `app/llm/`, `app/config.py`, `app/provider_health.py`, `app/llm/profile_rotation.py`, `providers/`.
- Persistence and continuity: `app/state.py`, `app/db/`, `app/memory/`, `app/compaction.py`, `app/daemon.py`.
- GUI/server/event transport: `app/server/main.py`, `app/server/static/gui.html`, `app/server/static/chat.html`, `app/server/static/canvas.html`.
- Skills and MCP: `app/skills/`, `app/mcp/`.
- Browser and visual surfaces: `app/tool/browser_use_tool.py`, `app/agent/browser.py`, `app/canvas/`, `app/nodes/`.
- Android: `android/app/src/main/`, `android/runtime/`, `ANDROID-MISSION-REPORT.md`, `android/ANDROID-CHECKLIST.md`.
- Desktop companions: `desktop/macos/`, `desktop/windows_hub/`, `desktop/mobile/`.

The plan assumes the existing runtime remains the source of truth. Documentation claims must not be used as a substitute for current route, schema, source, and test inspection in later slices.

## 3. Target architecture

### 3.1 Shared capability kernel

Add no second agent engine. Expose the current engine through a versioned capability kernel with these logical contracts:

- **Conversation service:** create/resume/switch/archive/delete sessions; append user/final messages; expose streaming deltas and final completion records.
- **Run service:** start, pause, retry, cancel, stop, resume, attach and inspect runs; preserve finish reason, partial state, errors, and journal identity.
- **Task service:** create/update/query task DAG nodes, dependencies, waves, progress, verification, artifacts, and Team103 worker state.
- **Workspace service:** bounded file/project operations, safe edits, diffs, search, project intelligence, import/export and artifact references.
- **Tool/skill/MCP registry:** discover capabilities, expose schemas, apply policy, record calls/results, and surface availability per platform.
- **Provider service:** named profiles, secrets references, endpoint/model selection, health, connection test, per-run overrides, token/context usage, failover and local/offline backends.
- **Permission service:** normalize proposed actions into reviewable requests, evaluate policy, collect allow-once/deny/allow-session decisions, and emit an audit event.
- **Event service:** publish typed lifecycle, token, tool, permission, task, artifact, browser, error and progress events with run/session correlation IDs.
- **Artifact service:** persist generated files, diffs, screenshots, browser snapshots, logs and reports with workspace-relative provenance and content type.
- **Verification service:** run existing project-aware verification and return machine-readable evidence; never infer success from a UI action alone.

These contracts should be transport-neutral. REST/WebSocket, Android JSON pipes, CLI callbacks, desktop WebSocket clients, and messaging adapters become clients of the same services rather than independent state machines.

### 3.2 Event and state model

Use the existing journal/session persistence as the durable backbone. Extend it only through migrations and additive fields/tables. Every user-visible operation should carry:

```text
account/profile → workspace/project → session → run → task/tool event → artifact/verification
```

Minimum event envelope:

```text
id, type, timestamp, session_id, run_id, task_id, actor, status, payload, provenance
```

Requirements:

- Events are append-only for audit history; current state is a projection.
- Reconnects replay from a cursor and do not duplicate final answers or tool events.
- Cancellation and provider failure are first-class terminal outcomes.
- Artifacts point back to the exact run/task/tool that produced them.
- UI clients may cache projections but may not invent lifecycle transitions.

### 3.3 GUI shell and information architecture

Keep the existing web GUI routes and panels. Evolve them around a shared shell:

```text
App shell
├── Workspace/project switcher
├── Conversation and run surface
│   ├── clean final-answer transcript
│   ├── live activity/timeline
│   ├── plan/task graph
│   ├── permission requests
│   └── stop/retry/regenerate/continue actions
├── Workspace explorer and editor
├── Artifacts/diffs/verification
├── Browser/visual activity viewport
├── Providers/models/context/usage
├── Sessions/history/search
├── Git and integrations
└── Settings/help/diagnostics
```

The existing separation of final chat answers from internal activity should remain. New controls must be enabled by server capabilities and should degrade clearly when a backend does not support them. Keyboard shortcuts, context menus, drag/drop, loading, error, tool, progress and thinking states should be represented as typed UI state, not inferred from text.

### 3.4 Workspace, artifacts and collaboration

The workspace layer should treat a project as a bounded resource with:

- project/workspace identity and root;
- file tree, safe edit and diff APIs;
- task/run/artifact links;
- local-only versus shared artifact visibility;
- conflict/version metadata for edits;
- export/import boundaries;
- optional collaboration presence and comments.

The first sharing boundary is a single revision-checked snapshot. Authenticated owners create, list and revoke links. The recipient page exchanges a random URL fragment for one immutable file using a dedicated header. Only the digest indexes the process-local copy; the token never becomes a workspace API key. Recipients cannot follow the source path, view later revisions or manage links. The bound is 16 × 4 MiB for 15 minutes per process. Add presence, locks or merge support only after the session/run model can distinguish actors and permissions.

### 3.5 Visual agent and browser adapter

Keep Playwright/Chromium as the current verified browser backend. Introduce a browser-provider interface rather than making a named browser a hidden dependency:

```text
BrowserProvider
├── navigate / inspect / click / type / scroll / tabs
├── screenshot / viewport / DOM or accessibility snapshot
├── download/upload with trust policy
├── browser activity events
└── cleanup / isolation / capability report
```

The visual surface consumes browser activity events and artifacts. It must support a text/activity-only fallback, because Android, remote browser, headless server and unsupported platforms may not have an embeddable live viewport. The source prefers Obscura. With the pinned executable pair it starts a private authenticated CDP server on loopback and connects through Playwright. It reports selection and fallback separately. The runtime is optional and never downloaded on agent startup; the bundled Chromium path remains independently testable.

### 3.6 Animated character surface

Add the character as an optional presentation component, not as agent identity or a required runtime dependency. It consumes normalized activity states such as `idle`, `thinking`, `tool-running`, `waiting-for-permission`, `streaming`, `success`, `partial`, `error`, and `offline`.

Source implementation: `app/server/static/shs-agent-profile.jpg` is the existing repo portrait introduced in `bc743e0` (460 × 460, 17,697 bytes), displayed at 64 × 64 CSS pixels. The local `shs-agent-placeholder.svg` (160 × 160 viewBox, 876 bytes) backs failed loads. Neither asset was changed. The GUI applies CSS motion to the image and status cue, disables motion for the system preference and remembers an explicit off switch. The repository identifies this as SHS-Agent; independent GitHub image provenance and a separate redistribution grant have not been established. Verify rights before redistribution; see `NOTICE` for branding limits.

### 3.7 Provider/model management

Build on the existing provider router, profiles, credential pool, health and settings routes. Normalize a provider profile into:

```text
profile_id, provider_kind, display_name, base_url, model_id,
credential_reference, capabilities, context_limit, output_limit,
thinking_support, streaming_support, tool_call_support, health_state
```

Rules:

- Secrets remain in the existing protected store or platform keystore; UI receives masked metadata and references, never raw keys.
- A run may select a profile/model override without mutating the global default.
- Connection test, model discovery and actual run failures must be distinct statuses.
- Provider capability differences are explicit; unsupported thinking/tools/streaming are not faked.
- Existing OpenAI-compatible, Anthropic, Google, Mistral, Bedrock, Ollama, GGUF, Hugging Face and custom routes remain available.
- Context/token display comes from actual usage and configured limits, with unknown values shown as unknown.

### 3.8 Native platform shells

Use one capability kernel with platform-specific shells:

- **Web/Linux:** retain FastAPI, WebSocket, CLI and current static GUI; add capability negotiation and event cursors.
- **Android:** retain the native Kotlin/Compose tabs and engine service; expose the same run/session/artifact contracts through the existing bridge. Keep mobile-first navigation, keyboard/insets, foreground lifecycle, offline setup, notifications and resume behavior native.
- **Windows:** evolve the tray hub into a native launcher/status/notification shell that can open the GUI or host a future native surface; package with a reproducible installer.
- **macOS:** evolve the menu-bar companion with native status, notifications and launch/open actions; package/sign through a reproducible app build.
- **Linux desktop:** provide a supported desktop launcher/package around the existing server/GUI and CLI, without requiring a browser-only workflow.
- **Mobile node/iOS possibility:** keep the node protocol separate from the full Android app; do not claim iOS parity until a native implementation is designed and tested.

Every shell reports capabilities and lifecycle state. No shell should duplicate provider, session, task, permission or artifact business logic.

## 4. Planned work sequence after Slice 1

### Phase A — Research and contract freeze

1. Obtain primary sources for Claude Code Desktop/Android/Code Android and each named inspiration product; record URL/repository, access date, license, observed feature, and confidence.
2. Convert the checklist into acceptance tests with `WORKS`, `PARTIAL`, `BROKEN`, `MISSING`, and `UNVERIFIED` evidence rules.
3. Inventory current routes, schemas, migrations, Android bridge messages, CLI commands, GUI actions, provider profiles, and tests from source—not only docs.
4. Freeze preservation contracts: identity/attribution, configuration precedence, session continuity, finish reasons, permissions, tool schemas, and existing entry points.

### Phase B — Shared contract and observability foundation

1. Define typed capability, event, permission, artifact, provider-profile and run/task schemas using additive versioning.
2. Add projections/cursors only where existing persistence cannot support reconnect-safe event replay.
3. Map every current UI and CLI operation to the shared services without changing behavior.
4. Add contract tests for CLI, web, Android bridge and desktop clients against the same local fixture provider.

### Phase C — GUI completeness

1. Complete the existing web GUI rather than replacing it: action menus, selection/context actions, regenerate/retry/stop, permissions, search, drag/drop, activity/progress, thinking/context/usage, artifacts and browser activity.
2. Keep clean transcript versus activity separation and preserve mobile responsive behavior.
3. Add accessibility, reduced-motion, keyboard and error-state acceptance tests.
4. Exercise golden paths in a real browser with the dev server; unit/type tests are supplementary, not UI proof.

### Phase D — Workspace, artifacts, visual browser and optional character

1. Link workspace/project/task/run/artifact state and add artifact inspection/export.
2. Stream browser activity and screenshots through the event service with trust, size and redaction policies.
3. Keep Chromium/Playwright as the verified backend; add alternate browser adapters only behind the provider contract.
4. Add the animated character only after the asset/license decision, with reduced-motion and disabled modes.

### Phase E — Provider and model UX

1. Build named profile management on existing settings/secrets/profile rotation.
2. Add connection test, model discovery, per-run override, capability display, usage/context view and explicit unsupported states.
3. Test every existing provider family with local fixtures and separately label live-vendor verification.
4. Preserve offline GGUF/Ollama and universal custom endpoints.

### Phase F — Native platform parity and packaging

1. Finish Android device validation before calling Android complete; cover setup, lifecycle, keyboard/insets, notifications, cancellation, resume, offline and storage.
2. Implement Windows/macOS/Linux desktop shells incrementally from the shared contracts; remove placeholder claims only when tested.
3. Establish reproducible debug/release packaging, signing, update/rollback behavior and license/notice collection for each target.
4. Keep platform limitations visible rather than silently falling back to a less secure or less capable path.

### Phase G — Integration, performance and release gate

1. Run end-to-end CLI, web, Android, desktop, browser, provider, multi-agent, permission, artifact, Git and recovery scenarios.
2. Measure startup, first token, event latency, reconnect replay, task throughput, memory, browser resource cleanup and mobile battery/storage constraints.
3. Run security review for shell/browser/uploads/secrets/remote endpoints, especially any collaboration or external browser control.
4. Build all requested artifacts, inspect manifests/signatures/hashes, and obtain explicit JD go-ahead before any push or release.

## 5. Acceptance gates

A later slice may not claim completion if any gate fails:

- **Preservation:** existing tests and entry points pass; no identity or branding replacement; no removed feature without explicit approval.
- **Behavioral truth:** run/task/permission/error/partial states come from the engine and journal, not UI guesses.
- **Cross-surface parity:** the same scenario produces equivalent session, artifact, tool, permission and finish records through CLI, web and native shells where the capability is supported.
- **Security:** secrets are masked and protected; workspace paths are bounded; uploads/downloads/browser actions obey trust policy; collaboration is authenticated and authorized.
- **Platform evidence:** every claimed platform has a real run on that platform or is explicitly labeled `UNVERIFIED`.
- **Research evidence:** named-product comparisons cite primary sources and distinguish observed fact, inference and design choice.
- **Packaging:** artifacts are reproducible enough to inspect, signed where applicable, accompanied by notices, and not pushed/released without JD approval.

## 6. Risks and decisions

- **Risk — duplicating state in each UI.** Decision: shared event/service contracts and one durable journal.
- **Risk — overstating inspiration parity.** Decision: unverified-by-default research notes and source-backed acceptance criteria.
- **Risk — browser/provider feature mismatch.** Decision: capability negotiation and explicit unsupported states.
- **Risk — Android is treated as desktop in a wrapper.** Decision: retain native Compose/service flows and require physical-device evidence.
- **Risk — animated branding becomes identity replacement.** Decision: optional presentation layer, documented asset provenance, existing SHS-Code/SHS-Agent identity preserved.
- **Risk — collaboration expands scope before single-user correctness.** Decision: provenance and artifact correctness first; collaboration later.
- **Risk — packaging claims exceed tested outputs.** Decision: per-target build/verification records and explicit release gate.
