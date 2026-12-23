# SHS-Code audit — 2026-12-23

Baseline `e7d6ba5`, Python 3.12.3, Linux. Status is the **observed baseline**. The last column tracks verification after changes. P0 = blocks normal messaging or reports false success, P1 = broken flow/data loss, P2 = usability or maintenance. Evidence locations refer to the baseline. Open items are not claims of fixes.

## Reproduction environment

Installed `pip install '.[test]'` into a new venv, ran console scripts outside the checkout with isolated HOME and working directories. No user credentials used. Loopback OpenAI-compatible test service at `127.0.0.1:18775/v1` returns identifiable replies, SSE, JSON, tool calls, delays and HTTP failures. Server `18776`, MCP host `18777`. Use the actual entry points for repeat checks. Baseline full pytest: 880 passed, 3 skipped, 1 failed (T1). Temporary probes/logs under `/tmp/opencode` are local; durable regression cases belong in `tests/`.

|ID|Priority/status|Evidence / symptom|Verification|
|---|---|---|---|
|B1|WORKS|Installed wheel, `shscode 'Hello! How are you?'` and `--continue` via local Universal provider; second request includes the first question and response. `Hi TOOLPLEASE` actually runs Python, returns 42.|Baseline|
|C1|P0 BROKEN|`app/cli.py:224-235,2290` interactive Hello World shows header without a reply. Rich 15 `out` rejects `markup` and `soft_wrap`, state still marks text rendered.|WORKS: `test_rich_stream_prints_literal_reply` red → green|
|C2|P1 BROKEN|`cli.py:180,2235` sending `Hi [/x]` crashes REPL with `MarkupError`; bracketed command help disappears.|WORKS: `test_rich_prompt_is_literal` red → green|
|C3|P1 BROKEN|`cli.py:2094,2201,2236,2541` drops piped second prompt, rejected message replaces retry target, `/status` says session `-`; interactive `--session/--continue` ignored. `:1950` switch just writes a log.|WORKS: `test_cli_three_turns` red → green, plus `/new` and `/sessions switch` subprocess|
|C4|P1 UX|`cli.py:2423-2537` bad TOML placement prints traceback. HTTP 401 prints an assistant error and exits 0. Detached launch allocates an ID never created in DB, always marks finished.|WORKS: `test_bad_config_cli`, `test_provider_error_cli` red → green; `test_detached_error` real fork + registry + HTTP 401|
|C5|P1 UX|No config: `shscode 'Hello! How are you?'` returns `Task complete.` from MockLLM demo with no indication or setup advice (`llm.py:126`, `cli.py:2510`).|WORKS: `test_demo_cli` red → green, setup advice on stderr|
|A1|P0 BROKEN|`agent/toolcall.py:914`, `llm.py:472`: real OpenAI SDK pointed to loopback answers first turn, second returns `Cannot send a request, as the client has been closed.`|WORKS: `test_cli_three_turns[openai]` subprocess and real SDK|
|A2|P1 BROKEN|`agent/base.py:428-460,492,1003`, `db/session.py:470`: two turns create two session IDs but share a journal task; repeated prompts filtered; chat directive stacks and survives into tasks; latest selection ignores archived/interrupted preference and last activity.|WORKS: `test_cli_three_turns`, `test_latest_respects_archive_and_activity`, gateway and resume tests|
|A3|P0 BROKEN|`messaging/gateway.py:108-135`: simultaneous adapter messages for same webchat client return `Agent not idle` and `Agent completed with no text output`; failed caller resets running agent.|WORKS: `test_gateway_concurrent_messages` red → green|
|P1|P0 BROKEN|POST `/settings/model` with `{"model":"alpha"}` → 500 `Config.save_llm() missing ... self` after mutating live settings (`server/main.py:1131-1148`).|WORKS: `test_model_settings` red → green including reload and failed-write rollback|
|P2|P1 BROKEN|`llm/llm.py:339-419`: HTTP 200 JSON from stream-ignoring endpoint burns all steps (`Hi JSONONLY --max-steps 2`); `llm.streaming.enabled` ignored.|WORKS: `test_universal_json` both modes red → green, one HTTP call each|
|P3|P1 BROKEN|`llm/offline_router.py:42` undefined `Llama` on GGUF cache miss. `migrations/env.py:92` undefined `Path` causes silent workspace fallback. Ruff F821 also flags type-only GitHubProvider (`server/main.py:866`).|WORKS: `test_gguf_cold_load` (stub loader), `test_migration_workspace` (Alembic current) and Ruff F821 red → green|
|P4|P1 BROKEN|`config.py:590-619,721-733`: reversed non-overriding dotenv order; provider detection after key selection; file values win over documented environment overrides. `llm.py:1078` missing endpoint silently uses mock.|WORKS: `test_provider_env` and `test_missing_endpoint` red → green|
|S1|P0 BROKEN|`server/main.py:475-488`: POST `/run/sync` with just `prompt` → 200 finished with `int < NoneType` error; ignores session ID, accepts invalid steps, reports errors as finished.|Open|
|S2|P1 BROKEN|`server/main.py:546,1239,1459`: only REST tasks registered; GUI Cancel cannot find WS runs. Idle socket creates phantom running session, bad frames crash, invalid limits silently accepted, errors/done confused.|Open|
|S3|P1 BROKEN|`server/main.py:335`, `db/session.py:348`, `agent/base.py:636` truncate long final answers. `server/main.py:1089` does not close memory reader. `/tools` lists only 5 tools (`:1172`).|Open|
|U1|P0 BROKEN|`server/static/chat.html:458,514,917`: two Connect handlers, unconditional CDN dependency. `:639,645,782,789` appends step output again, Clear changes local ID only, disconnected Send destroys draft; hardcoded 30.|Open|
|U2|P1 MISSING|`chat.html:812` sends attachments ignored by `server/main.py:1435-1463`; file-only message rejected after UI clears it.|Open|
|U3|P1 UX|`static/gui.html:964-983,1056-1098,1497`: old socket reconnects over replacement; dead send button after disconnect, races first send and duplicate send, no cancel feedback, continue mixes transcripts; settings errors hidden (`:1568`).|Open|
|M1|P0 BROKEN|`mcp/server.py:79-98`: bundled server `POST /tools/call` valid JSON → 422 `query.req` (function-local postponed annotation). `run_mcp.py` discovery and model message do work.|Open|
|M2|P1 BROKEN|`mcp/client.py:126,164,180`: bad discovery, EOF and stdio isError treated as successes; only first text block read. `agent/shscode.py:267-302` retains disconnected proxy on follow-up.|Open|
|R1|P0 BROKEN|`agent/orchestrator.py:382-410`: `shscode-multi --mode plan 'Hi FAIL401'` reports APPROVED and ✓ Engineer for provider error, duplicates final, overwrites state/steps.|Open|
|R2|P1 BROKEN|POST `/multi-agent` roles `["qa"]` short prompt returns Engineer. `orchestrator.py:165,225-236,432`: small ignores session, subsets count absent dependencies, skipped stage never signals downstream (hang).|Open|
|T1|P2 BROKEN|`tests/test_v31_perfection.py:603` checks every `node.*.js` on host, failed with two unrelated PIDs during browser setup. Tool cancellation lacks process reap (`tool/node_execute.py:34`).|WORKS: `TestNodeExecuteTimeoutKill` targeted child return codes; cancellation left PID 12899 live before, both timeout and cancellation pass after|

Chromium baseline with CDN blocked: `marked is not defined`, draft lost, Enter did nothing, Clear kept old socket. WS probe: cancel false during delayed request; 5,124 characters cut to 4,000. Detached CLI printed `detached-84cb02`, then used `9e238d63-5bf`. After a runtime restart `/tmp` was cleared; use `~/.cache/shs-audit/bin/python` and isolated `~/.cache/shs-probes` for checks.

Next: repeated turns, provider and server flows, browser, MCP and orchestration. Rerun full suite and fresh wheel flows before reporting. Third-party live providers/channels, optional hardware and other operating systems remain unverified.
