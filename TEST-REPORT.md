# Source verification after `07631d9` (2026-12-31 UTC)

## Tests, browser checks and preservation

- `python -m pytest -rs` with four workers, an isolated `HOME` and Chromium enabled: **1,156 collected, 1,153 passed, 3 skipped, 0 failures, 0 errors, 2 warnings in 147.75 s**. The skips were two Linux OpenShell/sandbox cases and optional AsyncSSH. The warnings were a temporary Fernet key and a provider-detection test without a configured model. No browser test was skipped.
- `python -m pytest -n 0 -rs android/runtime/test_mobile.py`: **9 passed in 4.76 s** outside the default collection. This exercises the Python bridge, not an installed Android app.
- Browser tests launched the source FastAPI app on loopback with Uvicorn and drove headless Chromium. `tests/test_gui_turns.py` checks the nine distinct animation names and reduced motion, Plan approval, cancellation, draft preservation, action menus and search after edit/delete. The parallel-tool and delta transitions in the character test use injected events. `tests/test_gui_slice5.py` exercises Copy, Like, Delete, Edit, Retry, Regenerate and Stop. `tests/test_gui_slice12.py` covers the portrait switch, fallback and navigation.
- `tests/test_browser_runtime.py` uses a real changing **local** page with a fixture agent: observed distinct screencast frames, ongoing updates while expanded, a frozen paused image, Escape focus return, tab change, resume and close. `tests/test_frames_slice12.py` checks viewer/session isolation for both stream frames and screenshot events. CDP fallback and slow-send tests use fixtures. No real Obscura installation or live model was involved.
- The first focused run exposed two pipeline fixture failures. One-word mock replies triggered the engineer's minimum-output retry and a second permission request. The fixture now describes the actual tool outcome in a full report. Both decisions and Stop passed on rerun (3 tests in 6.53 s) without weakening the production gate. Focused checks overlap the full suite.
- All six entries in `release/SHA256SUMS-4.5.0` verified. All eight files in the untracked `release/` directory matched their pre-work SHA-256 values. No package rebuild, publication or push. Results describe source, not the packaged GUI.

## Local speed measurements

Linux x86-64, Python 3.12.3, Playwright 1.66.1, headless Chromium 161.0.8219.4. Ran `python -m scripts.slice10_bench --browser` in an isolated home before the full suite. Omit `--browser` to run without Chromium. The numbers below are from one invocation, not a best-of comparison or a packaged-release benchmark.

| Measurement | Observed | Method |
|---|---:|---|
| 100 cold estimates | 159.168 ms | Median of 11 batches of fresh 80-message histories; construction excluded |
| 100 warm estimates | 2.344 ms | Median of 11 batches reusing cached message sizes; same token counts |
| Trim 80 messages to 20 | 1.686 ms | Median of 11 trims to a quarter budget |
| Plan, serial dispatch | 93.776 ms | Median of 11 batches of four reads, one write, four reads |
| Build, grouped reads | 32.199 ms | Same calls, 10 ms simulated work per call, ordered results |
| First streamed text | 1.373 ms | Median to first callback across 12 loopback Chat requests |
| Complete reply | 31.918 ms | Same 12 requests; fixture waits 30 ms between two pieces of text |
| TCP connections | 1 | 12 requests alternating two fixture credentials |
| First screencast frame | 88.037 ms | Single sample from a ready 960 × 640 page changing color every 40 ms |
| Frame interval | 84.291 ms | Median of 30 successive Chromium capture intervals |
| Capture throughput | 11.868 fps | 30 intervals divided by elapsed time from first to 31st frame |

The cold batch took **67.90×** as long as the warm batch. Build took **65.66% less time** than serial Plan dispatch for the simulated workload (2.91× ratio). These are within-run controls, not a previous-version baseline. No model, external network or human approval latency was measured. The browser timings stop at the capture iterator, before WebSocket delivery, image decoding or display. They exclude browser startup and do not establish sustained frame rate, memory use or battery cost on other platforms.

---

# Live Astra native Responses — PASS on retry (2026-12-31 UTC)

Ran the source CLI at `697ab25` twice with separate, empty workspaces and fresh homes. The task was to write `intervals.py` implementing `merge_intervals` for a one-pass iterable of closed integer intervals. Both runs used `api_mode: responses` and the local proxy’s only advertised alias, `claude-sonnet-4-5`, configured for `openai/responses/gpt-6.3-astra`. The trace verifies the native API path to that proxy, not independent upstream model identity.

- **First attempt:** The editor created the file at step 4. Eight streams completed, but the ninth returned `Upstream HTTP/2 stream failed` after HTTP 200. The CLI reported the provider error and exited 1.
- **Fresh retry:** All 17 requests were `POST /v1/responses` with HTTP 200: one JSON response and 16 streams ending in `response.completed`. Subsequent requests included tool outputs. The editor created the file at step 5, and the CLI finished at step 16 (`final_answer`, exit 0). No Chat Completions requests were observed.
- **Independent verification:** Both unmodified files matched a reference based on half-unit coverage for all **54,241** ordered sequences of 0–4 valid intervals with endpoints in `[-2, 2]`, supplied as iterators. This covers nested intervals, shared endpoints, one-unit gaps and isolated points. Both also preserved mutable inputs, handled endpoints of ±10¹⁰⁰ and raised `ValueError` for all three reversed-interval cases. Each implementation sorts a copy and scans it once, meeting the O(n log n) requirement.

No SHS-Code defect was identified. No application or proxy changes were needed.

# Slice 18 — final verification (2026-12-31 UTC)

Linux x86-64, Python 3.12.3, source baseline `acc0e44` (Slice 17). The existing packages were not rebuilt. The full suite exercises source, not the contents of those packages.

## Tests and isolation fix

- With Chromium enabled and a fresh `HOME`, `python -m pytest -n 0 -rs` collected **1,121** tests: **1,118 passed, 3 skipped, 0 failed**, with 2 warnings in 284.17 s. The skips were two Linux sandbox checks and the optional AsyncSSH test. The warnings concerned a temporary Fernet key and a provider-detection fixture.
- Reproduced the eight configuration-dependent failures from Slice 14 with `max_steps: 30` in a temporary home. The tests changed directories or environment variables after `app.config` had cached the home path. A fixture now isolates that path for `TestMaxStepsConfig` and `TestModes`. All 22 tests in those classes passed with the saved setting still present. Production configuration precedence is unchanged.
- The first four-worker run exposed two order-dependent failures: a development configuration cached by a step-budget test reached the resume-protocol tests. Resetting `Config` before and after the isolated tests fixed the eight-test reproducer. The full four-worker rerun with a configured home (`python -m pytest -rs`) finished with **1,118 passed, 3 skipped, 0 failed, 2 warnings in 174.59 s**. Serial, parallel and focused runs overlap; do not add them.
- `python -m pytest -n 0 android/runtime/test_mobile.py` passed **9** additional bridge tests outside the default `tests/` path. This is host-side Python coverage, not an Android install or launch. The 24 Responses tests and 56 GUI-module tests are already included in the main suite.

## Live Astra coding task

The source CLI ran in an empty workspace with a separate home. The local proxy rejected the literal `gpt-6.3-astra` name with HTTP 400. Its `/v1/models` endpoint advertised only `claude-sonnet-4-5`, configured to route to `openai/responses/gpt-6.3-astra`. The retry used that alias and explicit Responses mode without changing the proxy. This verifies the configured proxy path, not direct vendor access or independent upstream identity.

The CLI created `runs.py` and `test_runs.py` to count consecutive equal values in an iterable. Eleven streamed `POST /v1/responses` turns returned HTTP 200 and `response.completed`, with tool outputs carried into subsequent requests. The CLI exited 0 after `terminate` at step 11. All four generated unit tests passed on independent rerun. A separate reference implementation matched all 3,280 sequences of lengths 0–7 over `{-1, 0, 1}`; a case with unhashable list values also passed.

## GUI and preservation

The source desktop launcher and existing `shscode-gui-linux-4.5.0` each served version 4.5.0 on loopback in a fresh Git workspace. In Chromium, all **16 panels** opened on each host, the one-command terminal returned `5555` for `expr 1234 + 4321`, and the 390 × 844 layout supported keyboard navigation, Escape focus return and opening Workspace. No page exceptions or HTTP 5xx responses occurred. Both hosts exited 0 on SIGINT.

The sidebar had 16 panels but the Help reference listed only 14. Added **Skills & MCP** and **Providers** in source and corrected the [GUI guide](docs/GUI_GUIDE.md). The browser regression now compares the Help entries with all sidebar labels in order. It and the seven static diff-viewer tests passed on a focused rerun. Expanded and collapsed Help were also checked on the source server at desktop and phone widths. The preserved binary still has the old Help text.

All six versioned files passed the release manifest. All eight files in `release/`, including the manifest and older Linux binary, retained their baseline hashes. No push or publication. See the [current checklist](TRANSFORM-CHECKLIST.md) for remaining platform limits.

---

# Slice 16 — verification report (2026-12-31 UTC)

## Packaged Linux GUI

Built the unsigned x86-64 one-file host from the patched source with Python 3.12.3 and PyInstaller 6.22.3. The first staging attempt exhausted the 512 MiB `/tmp` volume. Moving the build to the workspace volume resolved it. See [release notes](RELEASE-NOTES.md) for the binary size and SHA-256.

- Started `release/shscode-gui-linux-4.5.0 --no-browser` on a loopback port with a fresh home and Git workspace. `/healthz` returned `ok` and `4.5.0`. The GUI and both avatar assets returned HTTP 200.
- Chromium opened all 16 panels with no page exceptions or HTTP 5xx responses. A second instance rejected the occupied port. The first instance exited with status 0 on SIGINT.
- Checked the embedded Astra routing code, the static assets, the 29 built-in skills, LICENSE and NOTICE. All six v4.5.0 files passed `sha256sum -c SHA256SUMS-4.5.0` from `release/`. All six **pre-existing** files, including the older Linux host, retained their original SHA-256 values.

## Astra routing

The new local regression failed before the fix: `gpt-6.3-astra` selected Chat in automatic mode. With Responses forced and default thinking, it sent `temperature` instead of requesting encrypted reasoning. The fixed client recognizes the model name and uses the existing reasoning-model path. All 22 Responses and provider-management tests passed. This does not identify the cause of Slice 14’s upstream 503.

---

# Slice 14 — verification report (2026-12-31 UTC)

## Summary

Linux full-suite validation passed in an isolated environment. One reproduced GUI Help regression was fixed. The Astra call reached native Responses and made streamed tool calls, but the service later returned 503, so the live task did not complete. Android rebuild, install and launch remain unverified; the host has no CPU virtualization support and Gradle could not connect to its daemon.

## Baseline and preservation

- Repository: Linux x86_64, branch `main`, baseline commit `f62e980d0c47241d9c4401039b9a1ecd57568ae9`.
- At task start, both `TEST-REPORT.md` and `release/` were pre-existing untracked content. Neither was discarded. Existing `release/shscode-gui-linux-4.4.1` still hashes to `0412ca7a753a82c24854e57f2bc28cb34e0ce4c3a9de87356ce4f5537c16cccc`.
- No push, commit, or release action was performed.

## Linux CLI and Astra native Responses

The local CLI configuration selected model `gpt-6.3-astra`, `api_mode = responses`, and the `https://sub.omniai.cc/v1` endpoint. Trace evidence from the isolated CLI run showed native `POST /v1/responses` requests with streamed function-call output. Multiple streamed requests returned HTTP 200; a subsequent request returned HTTP 503, and the run ended in an agent error after three steps. Do not treat this as a successful end-to-end coding-task acceptance.

The run had created `ranges.py`. I independently executed its `compact` function and verified empty input, negative values, duplicates, unsorted values, iterable input, consecutive runs, and that the original input was unchanged. No provider key or other credential is included in this report.

## Android APK and emulator

- Existing debug APK SHA-256: `55278bb85cb982398a0208aa0f9b92d555809385776b767283f16e8fc9b15409`.
- Existing instrumentation APK SHA-256: `6da2e854804b35a429dc7bc68789187162386f877239d3057e1fe0d136e6a58d`.
- Rebuild and JVM-test attempts failed before tasks ran: the Gradle client could not dispatch to its daemon, which exited before receiving the build. Using the cached Gradle distribution, offline mode, a single worker and reduced heap did not resolve it. The APK hashes remained unchanged.
- `adb devices -l` showed no device. `/dev/kvm` is absent, and the downloaded emulator reports that KVM requires CPU `vmx` or `svm`, which this host does not expose. The emulator executable itself was downloaded and checksum-verified. The Android 11 system-image download was stopped before completion; no AVD was created.
- **Built:** not in this slice. **Installed:** no. **Launched:** no. **Exercised:** no.

## Full tests and fix

An initial full run against the host's saved `~/.shscode/config.yaml` had 1,090 passing, 8 failing and 3 skipped. The eight failures were configuration-resolution tests reading the host's `max_steps: 30` instead of their test fixtures. They reproduced only with the host configuration present; no configuration code was changed.

The only product regression found was `tests/test_v420_features.py::TestGuiDiffViewerStatic::test_help_mentions_diff_viewer`: Help omitted the existing diff-viewer legend. Restored the added/removed line explanation in `app/server/static/gui.html:1008`. The focused class then passed (7 tests).

Final full run, with Chromium enabled and an isolated `HOME`:

```text
1,098 passed, 3 skipped, 2 warnings in 211.14s
```

The three skips were two Linux sandbox/namespace checks and one optional AsyncSSH integration test. Both warnings were expected test-environment warnings for temporary Fernet encryption and a provider-detection fixture.

## Changed files

- `app/server/static/gui.html` — restore the concise workspace diff legend in Help.
- `TRANSFORM-CHECKLIST.md` — add Slice 14 evidence and remaining limits.
- `TEST-REPORT.md` — this report.
