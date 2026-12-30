# SHS-Code transformation — Slice 7 verification

2026-12-30 · Linux x86-64 · base `e539c69` plus working-tree changes. Local verification only; no push or release. The [checklist](TRANSFORM-CHECKLIST.md) counts 15 original requirements once: **2 working, 13 partial**. The CLI and preservation checks are working within their stated scope. This is not a cross-platform release sign-off.

## What changed

- **Slices 2–3, providers.** The browser editor could re-enable a disabled profile and could not clear a context limit or restore adapter-default thinking. The editor now preserves the enabled flag and submits explicit clears. A blank key on edit preserves the stored credential. Local provider tests exercise masking, model switching, connection tests, task-scoped reasoning and restart without altering the saved default. No paid vendor was contacted for verification.
- **Slice 4, visual activity.** The fallback previously stopped Playwright, started a second driver and called the first driver's closed Chromium object. It now launches the fallback on the existing driver, and a generic remote Playwright URL is no longer labeled Obscura. The avatar pulse respects reduced motion. A local SVG remains available when the remote image is unavailable.
- **Slice 5, workspace and actions.** Repeated journal paths reuse successful checks within one overview request. Newest task attribution, older linked tasks, workspace confinement and deletion between requests are covered. Uvicorn/Chromium tests use a fixture model/tool, project files and a real socket for approval, rejection, cancellation, message actions, skill/MCP toggles and responsive layout. This is not a live remote MCP test.
- **Slice 6, CLI and Android.** Implemented the advertised `/workspace`, `/permissions` and `/visual` handlers. `/visual <task>` submits a prompt through the ordinary turn path, not a guarantee of browser execution. Mobile startup reloads configuration after applying the connection, and successful CLI switches use the current profile and thinking state. A missing thinking field resets Android state to `default`.
- **Slice 6, desktop.** The shell wrapper and tests now use `desktop/build.py`, not the missing `desktop/packaging.py`. PyInstaller resolves the checkout, collects package data and modules, and includes the license rather than copying the entire application tree as raw data. The launcher hosts `/gui` on loopback in the system browser; it is not an embedded native WebView.

## Verification record

The first focused run had **216 passes and 5 failures**: three stale desktop module references, the CLI dispatch inventory and a mobile profile replaced by cached mock settings. The expanded focused rerun passed **224 tests**, including real Chromium. The subsequent workspace-specific checks passed too. Runs overlap; do not add their totals.

- `python android/runtime/probe.py` passed on the host against a local HTTP fixture: all **60** command and alias paths, model/provider events, attachment handling, approved local shell work, denial, cancellation, conversation recovery, multi-agent/Team103, detached attach, terminal and nine panels. Some verbs intentionally use help, status or invalid-ID paths. This is not an Android UI run.
- The installed `shscode` entry point reported **4.4.1** and displayed workspace, permission, browser-preference and thinking state from a temporary project. `python3 -m compileall -q android/runtime app desktop tests`, changed-file Ruff undefined-name checks, shell syntax and `git diff --check` passed.
- Environment: Python 3.12.3, editable checkout, pytest 9.2.0, Playwright 1.66.1 with Chromium headless shell, FastAPI 0.168.4, PyInstaller 6.22.3. Use an isolated home, the project and test dependencies, `pyte`, Playwright with Chromium, and the installed CLI on `PATH`. The Python runs use `-o addopts=''` for serial execution.

## Performance evidence

| Local check | Before | After |
|---|---:|---:|
| Unconfigured Obscura → Chromium, Playwright driver starts per attempt | 2 | 1 |
| Real fallback to a usable page | 3/3 failed (`TargetClosedError`) | 5/5 opened; median 611 ms to ready |
| Repeated-path workspace overview, median of seven calls per revision | 2,815 ms | 298 ms |

The browser probe typed into a local form, clicked, captured a screenshot and cleaned up each time. There is no meaningful baseline startup latency for a failed launch. The workspace comparison alternated the baseline and current handlers in one process, with 100 synthetic journal rows each referencing the same 50 files in a real 250-file artifact directory. Responses matched exactly, including task ownership. This isolates repeated filesystem work, not database, HTTP or rendering latency. Timings depend on host load. No claim about first-token latency, mobile battery, memory or overall product speed follows from these numbers.

## Packaging and limits

Android uses `org.shslab.shscode`, `4.4.0-android.1` (code 1), ARM64 only, compile SDK 37, min SDK 30, target SDK 28. The older target is deliberate for the extracted Linux runtime. This is a sideloaded development configuration, **not Play-ready**. The application disables backups and the engine service is not exported. The separately supplied 982,514,782-byte `linux.shs` matched the pinned SHA-256 `a8e347b4dbeb27212288c9ea16dcb33b2f2ca807609ca96148fcd88a9db7a5e0`. The refreshed core matched all 436 tracked inputs checked against the working tree, plus the bridge. The pre-existing APKs and generated runtime were left untouched. `adb devices` reported no connected device; installation, physical-device UX and instrumentation execution are unverified.

Windows and macOS GUI commands were dry-run only. No installers, production signatures, update/rollback path, third-party license audit, live Obscura backend, multi-user sharing, product-specific research parity or complete cross-device scenario was verified. Keep the desktop server on loopback; its default local configuration does not require authentication. No artifacts were published.
