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
