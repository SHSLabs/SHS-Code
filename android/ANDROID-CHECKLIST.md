# Android parity ledger

Inventory taken before building, against `6c1b619` (4.4.0). Sources: `pyproject.toml`, `README.md`, `docs/{FEATURES,GUI_GUIDE}.md`, `config.toml`, `app/` including actual command dispatch, routes and assets, and `run*.py`. Each row includes all listed operations. A source reference defines scope; it is not an Android pass. Require evidence from the shipped payload, tests, or device, with any remaining dependency, blocker and alternative recorded in the report.

| ID | Surface and required behavior | Source / probe target | Evidence |
|---|---|---|---|
| A01 | Android 11+, ARM64-only APK, embedded Linux, first-run progress, recovery, updates preserve home and work, offline startup, licences | manifest, bootstrap, APK inspection | Pending |
| A02 | Native dark mobile UI, keyboard/insets, navigation, errors, reconnect, rotation, background notification and stop | activity, service | Pending |
| A03 | Guided setup: permissions, workspace picker, provider, protected key, endpoint, model, test message, change settings | setup and storage | Pending |
| A04 | Native streaming chat, tool activity, ask human, approve/deny, cancel, attach text, continue, history | Compose and agent events | Pending |
| A05 | Native browse/create/read/edit/save, import/export Android folders, shell input/output and interrupt | Compose, filesystem, terminal | Pending |
| C01 | `shscode`, `SHSCode`, `python -m app`, main, interactive/one-shot prompt, skin/color, model, profile, session, continue, max steps, version; help/?, exit/quit, clear, status | cli, __main__ | Pending |
| C02 | Detached fork, registry, liveness, logs, attach, runs, /bg, /tasks_bg, /sessions, /new, /branch, /resume, /pause, /stop, /continue, /history, /checkpoint, /rollback, /undo, /retry | cli, daemon, recovery | Pending |
| C03 | /tasks, /task, /plan, /verify, /team103, /mode, /profile, /config, /settings, /doctor, /log, /debug, /usage, /project, /env, /context, /compress | cli, doctor, modes | Pending |
| C04 | /model(s), /provider(s), /memory, /remember, /forget, /skills, /skill, /mcp, /tools, /channels, /connectors, /files, /search, /git, /github, /browser | cli dispatch | Pending |
| C05 | `shscode-sessions` list/history/send/spawn/delete/export; SQLite messages, tool calls, session restore, events, cancellation, FIFO/stuck detection, local and remote conversation | session_tools, state, conversation, events | Pending |
| C06 | Environment, TOML and profiles, schema validation, provider presets (7llm, ollama, ollama-cloud, opencode, openrouter, pollinations), logging, skins, hooks, home/workspace overrides | config, env, hooks, providers/ | Pending |
| G01 | `shscode-server`, run_server, health/root, config/max steps, settings/model, logs/recent, tools, /run, /run/sync, /runs, /sessions, cancel, messages/tool_calls, tasks, /ws, API key, CORS | server/main | Pending |
| G02 | /gui, /gui/status, responsive navigation, shortcuts, dashboard, agent, tasks, Team103, workspace files/file/diff, terminal/exec, git/status, GitHub, QA/verify, sessions, logs, memory, settings, help | server/static/gui.html | Pending |
| G03 | /chat, /ws/chat, WebChat adapter, text attachments, session continuity; /canvas, /ws/canvas, live A2UI, nodes, protocol, manager | server/static, messaging/webchat, canvas, nodes | Pending |
| G04 | Companion desktop tray, windows, notifications and remote control | desktop, docs/features/companion | Pending |
| R01 | Single, autonomous, ReAct, tool call, planning flow, browser/data analysis/MCP agents; identity, bounded steps, schema, lifecycle, task queue, supervision, planner and plan/act/observe/review/replan | agent, flow, supervisor, run_flow | Pending |
| R02 | `shscode-multi`, run_multi_agent, /multi-agent, /team103, plan/build, delegate/subagents, PM/architect/engineer/QA, profiles, routing and orchestrator | multi_agent, agent/roles, router | Pending |
| R03 | Team103 DAG, dependencies, waves, worker pool, AIMD, resource locks, conflict serialization, work stealing, journal/checkpoint, recovery/retry, merge, cancellation, task integrity | team103, task_dag, parallel_executor, recovery | Pending |
| R04 | QA, verification and risk, continuous QA, async DAG/logging, parallel tools, dedup, roles, model router, speculative execution, stream parser, context, intel/tiered memory, plan/prefix/semantic caches, prefetch, metrics, browser pool | verification, v4 | Pending |
| R05 | Short/long/session/project and user memory, recall, search, compaction, context views and rolling/noop/LLM pipeline condensers | memory, context, compaction, memory tool | Pending |
| R06 | Permissions, ask, pattern/LLM/ensemble, confirmation and rails; secrets encrypted store/registry and /secrets list/get/create/update/delete/check, redaction | permissions, security, secrets | Pending |
| R07 | Correlation, health, logs, metrics, OpenTelemetry OTLP, Prometheus, activity, token and cost tracking | observability, activity, llm | Pending |
| P01 | OpenAI, Anthropic, universal/OpenAI-compatible including NIM, LM Studio, custom registries, provider/model switches and overlays, streaming, native/text tools, safe mock | llm/llm, providers | Pending |
| P02 | Google/Gemini, Mistral, Bedrock, Hugging Face/hf, LiteLLM | llm, extras | Pending |
| P03 | Ollama, local/offline routing, direct GGUF llama.cpp | llm/offline_router | Pending |
| P04 | Retry, fallback, credential pools, rate limits, health, smart routing, profile rotation and usage | llm, provider_health | Pending |
| T01 | Persistent Bash, Python, Node, Git, package manager, command exit, timeout, cancellation, process groups, large output | tool/bash, python_execute, node_execute, _process | Pending |
| T02 | str_replace_editor view/create/replace/insert/undo, workspace, project_intel summary/architecture/entry/env/git/refresh, code_search text/symbol/filename/import/usages/callers, index/cache | tool, intelligence | Pending |
| T03 | planning create/update/mark/get, task_dag, verify, delegate, terminate, ask_human, memory read/write/append/user, cross_session_search, tool selection | tool, agent | Pending |
| T04 | browser_use navigation/click/type/screenshot/text/scroll/tabs, Playwright, Crawl4AI, web_search engines | tool, browser_pool | Pending |
| T05 | image_generate, data_viz PNG/HTML bar/line/scatter/pie/histogram | tool/image_gen, data_viz | Pending |
| T06 | platform_control GitHub/Vercel/WordPress/Hugging Face/Netlify/Discord/Telegram/REST; connector add/get/list/toggle/remove and token apply | tool/platform_control, connectors | Pending |
| T07 | Local Git status/commit/branch/push/pull/stash/diff/log, GitHub issues/PRs/create, suggested tasks, app identity, tokens, shim and trailers | git_intel, git_providers, server | Pending |
| T08 | GitLab, Bitbucket, Azure DevOps, Forgejo, Jira/Linear/Slack templates, resolver and webhook handler | git_providers, integrations | Pending |
| S01 | skill_manager, discover/use/install/manage builtin/user/project/installed skills; android-development, api-development, automation, browser-automation, c, coding, cpp, csharp, data_analysis, database-engineering, debugging, devops, documentation, git, github, java, javascript, kotlin, linux, mlops, php, python, research, security-engineering, sql, testing, typescript, ui-ux, web-development | skills | Pending |
| M01 | MCP client stdio and HTTP/SSE initialize/list/call/disconnect, proxy tools; run_mcp, run_mcp_server, server /healthz, /tools/list, /tools/call, auth | mcp | Pending |
| M02 | `shscode-channels`, gateway, channel listing, dispatch, routing, sessions, reply and shutdown; Telegram, Discord, Slack, Twitch, IRC, email, Signal | messaging, server/messaging_routes | Pending |
| M03 | WhatsApp Business Cloud verify/events, Teams, Google Chat webhooks, Matrix including SDK | messaging, server/messaging_routes | Pending |
| M04 | `shscode-cron` add/list/run/remove/trigger, channel output, webhook delivery; `shscode-webhook` create/list/sign/trigger/delete, request verification | cron, server/webhooks, webhook_router | Pending |
| M05 | Gmail OAuth and email tools, reading/sending mail | automation | Pending |
| M06 | Talk, wake word, microphone, recognition, speech synthesis, local and cloud voices | voice | Pending |
| I01 | SSH server/shell/gateway and SSH sandbox | ssh_server, ssh, sandbox | Pending |
| I02 | Docker runtime, Docker and OpenShell sandboxes | Dockerfile, sandbox | Pending |
| I03 | Memory and local file stores, S3/GCS, DB sessions/schema migrations | file_store, db, migrations | Pending |
