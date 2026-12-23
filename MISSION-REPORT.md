# SHS-Code audit and repair report

**23 December 2026 · Linux · Python 3.12.3 · SHS-Code 4.4.0**

Baseline `e7d6ba5` → tested code `25cbd6a`. All work is local on `main`. No push, release or version change.

## Outcome

**52 findings resolved: 20 P0, 27 P1 and 5 P2.** The [checklist](AUDIT-CHECKLIST.md) records the original symptoms, source locations, severity and verification for each finding. It includes one additional control, B1, that already worked. Of the 52 findings, 46 were broken behaviors, five were UX problems and one was a missing connection between existing UI and server functionality.

Sending a message could fail at several independent points. Rich could hide the answer, a second request could reuse a closed SDK client, two messages could compete for the same agent, and a disconnected browser could erase a draft. Even a visible answer could be cut short when saved, replayed or delivered. The repairs cover those paths from input through the next turn. A 5,124-character answer now appears once in WebChat, survives storage, and reaches the provider intact on a follow-up.

The other priority was accurate outcomes. Provider errors, interrupted streams, failed tool calls and skipped stages now reach their callers. A closed session can contain a partial task. Direct answers tell the user when no QA review took place.

## Verification results

| Full pytest run | Passed | Failed | Skipped | Warnings | What changed next |
|---|---:|---:|---:|---:|---|
| Baseline | 880 | 1 | 3 | 25 | Reproduced T1 and exercised real entry points. |
| First integration run after initial repairs | 923 | 15 | 3 | 24 | Fixed project discovery under `.cache`, replaced two source checks and addressed cache performance (T2, T3, T5). |
| `fb9c8eb` | 979 | 0 | 2 | 24 | Investigated subprocess and fixture warnings. Additional execution probes exposed T6–T9. |
| **`25cbd6a`** | **997** | **0** | **2** | **2** | **98.27 seconds, four workers.** |

- **Final command:** `python -m pytest -rs --tb=short`, with the audit virtual environment first on `PATH` and isolated `HOME` and `TMPDIR` under `.cache`. The two skipped cases are the non-Linux OpenShell stubs in `tests/test_sandbox.py:81,94`. Installing PyJWT enabled the earlier skipped JWT case.
- **Warnings:** `test_secrets_crud_guarded` uses a temporary Fernet key; its encrypted test data cannot survive a restart. `test_nvidia_api_key_resolves` supplies a non-OpenAI endpoint without a corresponding model. Both configuration warnings remain visible. The fork, fixture and closed-event-loop warnings were absent in the final run.
- **Packaging:** started with `pip install '.[test]'` in a fresh environment. Installed the default package in a second environment and rebuilt `shscode-4.4.0-py3-none-any.whl` from the tested code. `pip check` found no broken requirements. Standalone processes imported `app` from the second environment's `site-packages` outside the checkout.
- **Additional checks:** `ruff check app tests --select F821` and `git diff --check origin/main` passed. The focused run covering the final tool changes passed 154 tests with deprecations and unraisable exceptions treated as errors.

### Installed-package checks

The test provider on loopback served identifiable JSON and SSE responses, tool requests, delays and deliberate HTTP failures. The probe inspected outgoing messages, database-backed endpoints, logs, process exit codes and browser contents. It used isolated working directories and no personal credentials.

| Flow | Observed result |
|---|---|
| `shscode` and `SHSCode` | Bracketed text, a follow-up and `--continue` preserved dialogue. The agent ran Python `6 * 7` and received `42`. A memory write appeared in `/memory` and the next model request. JSON fallback succeeded; HTTP 401 exited 1. |
| `shscode-server` and detached workers | `/run/sync` continued a session and reported provider failure. `/run` in detached plan mode reached approval, stopped at one step as `partial`, and `--attach` returned 1. `--example` and `help` reached the provider literally. |
| `shscode-multi` and `/multi-agent` | A long direct reply was complete. HTTP 401 failed without approval. A QA-only request reached QA and reported insufficient input. |
| MCP | The installed HTTP client discovered four tools on the bundled host, invoked `terminate` with a known value and surfaced a missing argument. Separate regressions exercised a real stdio server. |
| Chromium WebChat | External requests blocked, 375×760 viewport: disconnected draft retained, one connection, Enter sent once, Clear changed sockets, long answer saved and replayed, Bengali text file delivered, binary input rejected, 401 followed by successful retry. |
| Chromium GUI | Cancel produced `interrupted`. Busy and disconnected drafts survived, reconnect restored Send, session selection replaced history, decimal steps failed validation, an invalid backend showed an error, a valid model saved, and a step override reset from 7 to 6. |
| Installed execution tools | Bash retained the directory, returned exit 27 with output and recovered after timeout. Node returned 42 and timed out a delayed script. Python returned 150,000 characters, nested stdout and a diagnostic on stderr. |

The standalone probe and logs are local audit artifacts in `~/.cache/shs-probes/` (`flows.py`, `suite-25cbd6a.log`, `wheel-25cbd6a.log`). Regression tests named below are in the repository. Browser checks were run separately from pytest.

## Findings, repairs and evidence

Each ID maps to the same row in the checklist. The evidence column identifies a regression that reproduced the failure before repair or an observed end-to-end result. The test counts above include the added regressions.

### CLI, continuation and detached runs

See [CLI regression tests](tests/test_chat_regressions.py) and [server turn tests](tests/test_server_turns.py).

| ID | Cause and repair | Evidence |
|---|---|---|
| B1 | Working control: one-shot Universal requests, conversation replay and Python execution. | First prompt and reply in the next request; real result 42 before and after repairs. |
| C1 | Rich rejected streaming options while the CLI counted the fragment as printed. Use supported literal output and record it after printing. | `test_rich_stream_prints_literal_reply` |
| C2 | Rich interpreted user brackets as markup. Render prompts and command text literally. | `test_rich_prompt_is_literal`; installed `Hi [/x]`. |
| C3 | Input handling lost piped follow-ups, replaced retry state too soon and ignored session selection. Preserve accepted prompts and switch the active conversation. | `test_cli_three_turns`: repeated question, `/status`, `--continue`, `/new`, `/sessions switch`. |
| C4 | Setup errors escaped to the terminal and workers could report success under the wrong ID. Report concise failures and propagate the registered session and outcome. | `test_bad_config_cli`, `test_provider_error_cli`, real fork in `test_detached_error`. |
| C5 | The unconfigured mock's generic completion looked like a real answer. Label demo mode and show setup instructions on stderr. | `test_demo_cli` in an empty workspace. |
| C6 | Linux epoll rejected ordinary log files; attach ignored the worker result. Read to EOF, follow live runs and return the recorded status. | `test_attach_regular_log`; attached HTTP 401 displayed the log and exited 1. |
| C7 | The parent announced launch before exec; forwarding lost plan mode and parsed prompts as options. Wait for startup, propagate errors, close newly allocated failed sessions and forward literal arguments. | Missing interpreter exited 2; existing session preserved. Installed REST → worker → attach verified plan, steps and literal prompts. |

### Message handling, delivery and routing

See [chat regressions](tests/test_chat_regressions.py), [channel protocol tests](tests/test_messaging_channels.py), [router tests](tests/test_agent_router.py) and [scheduler tests](tests/test_cron_enhanced.py).

| ID | Cause and repair | Evidence |
|---|---|---|
| A1 | Turn cleanup closed a reusable SDK client. Rebuild the closed backend lazily while retaining conversation and token accounting. | `test_cli_three_turns[openai]` with the real OpenAI SDK on loopback. |
| A2 | Session identity changed while journal work and directives leaked across prompts. Resume the conversation, separate fresh tasks, retain explicit resume or seeded work, and select recent eligible sessions by activity. | Exact repeated turns, archive/interruption checks and seeded-plan completion gates. |
| A3 | Concurrent gateway calls reset each other's agent. Serialize turns per conversation. | `test_gateway_concurrent_messages`: two ordered replies, one session. |
| A4 | The fallback searched past the current prompt. Use the current terminate reason and bound the search to this turn. | `test_terminate_reply_belongs_to_current_turn` checked answer and transcript. |
| A5 | Tool suggestions displaced the request and substring matches misclassified chat. Use per-request system hints and whole-word action matching. | `Read README.md` followed by chat; `sports` and `ready` cases. |
| A6 | Replay sliced each side of the dialogue at 4,000 characters. Let the existing context budget govern intact messages. | `test_long_dialogue_replayed_in_full` and exact browser follow-up capture. |
| A7 | Shared and adapter-specific slices dropped Unicode text. Deliver complete text, using ordered chunks where needed and byte limits on IRC/Twitch. | Ten delivery regressions: WebChat, six HTTP adapters, email and two line protocols; exact reassembly and ≤512-byte lines. |
| A8 | Agent creation escaped the gateway error path. Return one configuration message and allow retry without exposing setup details. | `test_gateway_setup_failure_and_retry` on direct and routed paths. |
| A9 | Discord passed heartbeat to the wrong API. IRC had competing readers and sent private replies to itself. Correct WebSocket setup, use one reader and reply to the sender. | Local Discord HELLO/IDENTIFY/message and IRC PING/JOIN/channel/private flows. |
| A10 | Slack reported partial delivery as sent; Discord continued after rejection. Stop at the first rejected chunk and return failure. | `test_partial_delivery_failure` rejected chunk two on both adapters. |
| A11 | Cron sliced channel and webhook results at 3,000 characters. Forward the full result to each destination. | `test_complete_cron_delivery` verified 5,142 characters on all three paths. |
| A12 | Cache eviction could close an active agent; shutdown raced adapter startup and missed webhook cleanup. Share the registry, protect busy agents through delivery and await shutdown. | Five lifecycle regressions, including capacity one, repeated lookup and server shutdown. |
| A13 | Webhooks bypassed routing; matched agents ignored prompts and tool limits or fell back silently. Apply route settings through MCP discovery, retain `terminate`, validate matched definitions and correct the YAML example. | `test_routing_yaml_applies_prompt_and_tools` and five invalid-route cases. Unsupported isolation requests fail explicitly. |
| A14 | Matrix could echo its own events and lacked transaction IDs. Signal used outdated paths and skipped nested envelopes. Resolve Matrix identity, filter events, send unique PUTs, poll Signal by account and send via `/v2/send`. | Local Matrix sync and three PUTs to `!room:local`; Signal direct and group replies. |
| A15 | A global Teams URL mixed regions. WhatsApp accepted empty events, lacked setup checks and documented an incorrect path. Keep each activity's URL, validate text and phone ID, and use the mounted webhook and Graph v24.0. | Interleaved regions, OpenAPI path comparison and webhook parser → gateway → local `/v24.0/123/messages`. |
| A16 | IMAP truncated and stripped plain text and marked failed fetches seen. SMTP generated oversized lines. Use non-marking reads, track dispatched IDs, inspect the selected MIME part and encode UTF-8 correctly. | Multipart inbox and seen flags; 12,000 ASCII characters round-tripped with 76-byte encoded lines. |

### Provider configuration and completion handling

See [provider and CLI tests](tests/test_chat_regressions.py) and [settings tests](tests/test_server_turns.py).

| ID | Cause and repair | Evidence |
|---|---|---|
| P1 | The model endpoint mutated live configuration before calling an unbound save method. Stage changes and activate after persistence. | `test_model_settings` checked reload and failed-write rollback. |
| P2 | A JSON response to a streaming request consumed the step budget. Honor the streaming setting and parse a complete JSON response immediately. | `test_universal_json`, one request in both modes. |
| P3 | Missing references broke cold GGUF loading and migration workspace resolution. Use the loader, import `Path` and correct the provider type reference. | Stubbed cold load, Alembic `current` against the selected database and Ruff F821. |
| P4 | Dotenv priority and provider/key selection were out of order; a missing endpoint fell through to demo. Apply the documented precedence and report the missing setting. | `test_provider_env`, `test_missing_endpoint`. |
| P5 | Failed saves modified live step limits, malformed YAML could be overwritten and clearing reused the override. Validate writes and restore the underlying project setting. | `test_budget_save_failure`, `test_budget_clear_after_restart`; reset 7 → 6. |
| P6 | Switching providers inherited old connection details and could claim success after save failure. Clear stale endpoint, keys and headers; validate the candidate before switching. | Registered provider reload, failed `/model` kept the old model on the wire, unknown provider rejected in CLI and Chromium. |
| P7 | Partial or malformed completions looked successful. Require stream completion evidence and propagate provider errors and length cutoffs. | `test_interrupted_stream`: early EOF, error event, bad frame and JSON cutoff each exited 1 after one request. |
| P8 | The first GGUF release removed a model still in use. Share a locked, weakly cached holder until the last router releases it. | Three routers shared one stub-loaded model; final release removed the cache entry. |

### Server, memory and browser

See [server regressions](tests/test_server_turns.py) and the installed Chromium checks above.

| ID | Cause and repair | Evidence |
|---|---|---|
| S1 | `/run/sync` compared a step count with `None`, ignored session IDs and reported errors as finished. Resolve defaults, validate inputs and return the actual outcome. | `test_sync_turns`: prompt alone, follow-up, error, invalid limits and missing session. |
| S2 | Socket work was invisible to Cancel; idle connections created sessions. Register cancellable turns across REST and both sockets, and create sessions on valid input. | `test_socket_lifecycle` on both routes: invalid frames, busy 409, cancel, provider failure, resend. |
| S3 | Independent output limits clipped final answers; the memory reader leaked and `/tools` listed a subset. Preserve the final answer, close readers and share the built-in registry. | `test_socket_long_reply`, `test_tools_and_memory`. |
| S4 | Memory paths were captured at import. Resolve the active workspace when reading. | `test_workspace_memory_view`: MemoryTool write visible through `/memory`. |
| U1 | Duplicate handlers, a required CDN, early draft removal and repeated output broke chat. Use one connection, a plain-text fallback, acknowledgment before clearing and one authoritative final reply. Clear starts a fresh socket. | Mobile Chromium with CDN blocked; Enter, Clear, long answer and 401 recovery. |
| U2 | The browser sent files the server ignored. Validate and pass nonempty UTF-8 text, including file-only prompts, with a 64 KiB combined limit. | `test_socket_attachment`; Bengali text reached the provider, binary input left the draft intact. |
| U3 | Stale callbacks, duplicate sends and hidden errors left controls and transcripts inconsistent. Guard socket changes, restore controls on cancellation, replace selected history and surface validation/save failures. | Desktop Chromium cancel, reconnect, transcript switch and settings checks. |

### MCP and multi-agent runs

See [MCP tests](tests/test_mcp_turns.py) and [orchestration tests](tests/test_orchestrator_turns.py).

| ID | Cause and repair | Evidence |
|---|---|---|
| M1 | FastAPI treated a local postponed request type as a query parameter. Bind the JSON body using a resolvable type. | `test_host_call_body`: valid call changed from 422 to 200, unknown tool returned 404. |
| M2 | Discovery errors, EOF and `isError` could masquerade as success. Validate results, retain all text blocks and retire disconnected proxies. | Real stdio EOF, noisy server, multi-block and error results, HTTP 503 and two turns on one agent. |
| R1 | The direct path overwrote failures and duplicated history. Preserve the actual state, steps and single answer; prioritize stage errors over approval text. | `test_fast_path_failure`, `test_small_turn_session`; installed multi CLI 401 exited 1. |
| R2 | Short prompts bypassed role selection; absent dependencies and incomplete skip notifications blocked downstream work. Respect subsets and session IDs and signal skipped stages. | QA-only REST request and a three-stage error → skipped → skipped run without timeout. |
| R3 | Stage summaries and history were clipped; direct answers implied QA approval. Preserve full text and display `COMPLETED (direct answer, no QA review)`. | `test_complete_stage_output`, `test_multi_direct_answer` and 5,124-character installed CLI answer. |

### Execution, indexing, logging and test reliability

See [execution regressions](tests/test_tool_processes.py), [subsystem tests](tests/test_deep_subsystems.py) and [cache benchmarks](tests/v4/test_semantic_cache_perf.py).

| ID | Cause and repair | Evidence |
|---|---|---|
| T1 | Node cancellation left a worker running; the old check counted unrelated host processes. Reap the worker and check the specific child. | A live orphan before repair; `TestNodeExecuteTimeoutKill` verified timeout and cancellation exit codes. |
| T2 | Ignored ancestor names outside the project suppressed indexing and search. Match ignore rules relative to the chosen root. | Nested `.cache/build/project` indexed, internal `build` excluded; all 12 original failures passed. |
| T3 | Two tests searched for code in its old location. Assert state transitions and session creation at runtime. | Two gateway turns checked reset state and counters; first valid socket message checked ID, goal and mode. |
| T4 | Propagated child log records lacked context fields. Populate them on both handlers. | `test_child_logger_context`: active agent and trace in console and file. |
| T5 | Per-candidate histogram intersections pushed cache misses past 15 ms under load. Bound comparisons and invalidate one cached miss on changes. | Original 29.09 ms miss; worst four-process 20-lookup average 2.35 ms. Unchanged limit passed; 2,500 Unicode pairs compared with `difflib`. |
| T6 | Stopping only the interpreter left commands and inherited pipes alive. Interrupt private POSIX process groups, close transports and await the worker. | Six failing cases passed: a real descendant's TCP connection closed after Bash, Python and Node timeouts and cancellations. |
| T7 | A fixed line marker swallowed output or hid nonzero exits. Subshells discarded state and commands could consume control input. Use per-command byte markers, a complete script, separate input and the shell's exit code on EOF. | Nine shell regressions covering 0/1/27, a 90,000-character line, literal markers, state, heredoc, malformed input and trace output. |
| T8 | Joining Python before draining the queue deadlocked on large output. Python-level redirection missed child output and treated stderr as failure. Start a fresh interpreter, drain both pipes concurrently and use its exit code. | 150,000 characters, nested stdout, exit-zero diagnostic, nonzero exit with partial output and installed `42`. |
| T9 | Test shells outlived their event loops; fixture scope rules were deprecated or unspecified. Clean up in a fixture and declare function scope. Test dependencies now require pytest-asyncio ≥0.24. | Strict warnings reproduced all three problems, then 21 affected cases passed. |

## Behavioral references and limits

- [Claude Code's CLI reference](https://code.claude.com/docs/en/cli-reference) and [Codex CLI](https://developers.openai.com/codex/cli/) describe resuming conversations, inspecting the current session and using external tools. The checks here verify the selected history on the wire, background log attachment, tool discovery and actual invocation. [Aider's chat commands](https://aider.chat/docs/usage/commands.html) provide reference points for clearing history, switching models and handling failed commands. The browser and CLI checks exercise those outcomes through SHS-Code's own controls.
- The repository's [earlier benchmark](Compare/methodology.md) uses request traces and artifacts to verify results. Its OpenCode and OpenHands samples used older versions and encountered substantial rate limiting. This audit used controlled local responses and did not run competing products or establish a comparative ranking.
- **External integrations:** local HTTP, WebSocket and TCP servers exercised protocol paths; some tests substituted credentials, provider responses, IMAP/SMTP clients or destinations. Live accounts, vendor delivery and real model quality remain unverified. Signal coverage is for normal/native HTTP polling. The tested MCP paths are stdio JSON-RPC and the bundled HTTP tools API. Protocol references: [Matrix](https://github.com/matrix-org/matrix-spec/blob/main/data/api/client-server/room_send.yaml), [Signal](https://github.com/bbernhard/signal-cli-rest-api/blob/master/doc/EXAMPLES.md), [Meta Graph API versions](https://developers.facebook.com/docs/graph-api/changelog/versions/).
- **Platform and scope:** testing used Linux and Chromium. Native GGUF inference, other operating systems, other browsers, Signal JSON-RPC mode and deliberately detached descendants outside a tool's process group were not tested. Detached launch requires `fork`. Per-route sandboxing and separate workspaces remain unsupported; a matching request for either now fails explicitly.
- **Compatibility decisions:** conversation replay still respects the context budget. Attachments are limited to the text format and size above. The internal direct-success verdict remains `approved` for compatibility; the displayed answer identifies that QA did not run. The findings cover the reproduced cases and do not establish that every possible configuration is defect-free.
