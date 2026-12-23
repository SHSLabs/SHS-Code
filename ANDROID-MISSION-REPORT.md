# SHS Code for Android — Phase 2

**23 December 2026 · 4.4.0-android.1 · local debug build · `org.shslab.shscode`**

The ARM64 app and its instrumentation APK built and passed artifact verification. The app is **13.21 MB**. Saving first-run setup starts a **982.51 MB** Linux download from GitHub automatically. A local archive is also supported. The app contains the project's Python implementation, CLI, web clients, skills and Android bridge. It runs the engine locally. A user who wants standalone inference must also supply a compatible GGUF model.

**Device status:** no Android device was connected and there was no usable emulator. The Android launcher, first run, screen layouts, Keystore, service lifecycle and hardware interactions have yet to run on a phone. The evidence below covers the signed packages, native code compiled for Android, JVM installer and state tests, desktop tests, and Linux AArch64 execution under QEMU. It cannot establish end-to-end phone parity.

The [44-row inventory and evidence](android/ANDROID-CHECKLIST.md) records the original scope from `6c1b619`, inventoried in `5cb8b33` before implementation. It distinguishes functional tests, dispatch or configuration checks, external prerequisites and platform limits. Android app and core code are unchanged from `0a56e7d`; `8a8775a` updates the verifier for Build Tools 37 and `527304f` adds the fresh ARM64 startup probe. The final rebuild sets the runtime URL in `assets/runtime.json` via `android/runtime/pack.py`.

## Local artifacts

Paths are relative to this checkout. Build outputs and the runtime live in ignored directories. For online setup, transfer only the app APK. For offline setup, also transfer the matching `linux.shs`.

| File | Bytes | SHA-256 |
|---|---:|---|
| `android/app/build/outputs/apk/debug/app-debug.apk` | 13,213,346 | `55278bb85cb982398a0208aa0f9b92d555809385776b767283f16e8fc9b15409` |
| `android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk` | 1,160,260 | `6da2e854804b35a429dc7bc68789187162386f877239d3057e1fe0d136e6a58d` |
| `android/generated/payload/linux.shs` | 982,514,782 | `a8e347b4dbeb27212288c9ea16dcb33b2f2ca807609ca96148fcd88a9db7a5e0` |
| `android/generated/assets/core.shs` (inside APK) | 1,203,532 | `dbd177527bfec18406b57e2c815ca2647af9313b377fb937941d7a4b5452cb9f` |

`apksigner` verified v2 signing and one matching Android Debug signer on both APKs. Certificate SHA-256: `52ac5a899b87c6a8c711ffb60bf1c1e287395c3ddb0007b6ea0f1d91634aaffd`. Both passed `zipalign -c 4`. `aapt2` confirmed the launcher, foreground service, AndroidJUnitRunner target, API 30 minimum, target 28, `arm64-v8a`, native extraction, debug mode and disabled backups. DEX data compresses to 11,315,892 bytes. The APK excludes `linux.shs` and contains both AArch64 launcher files. The verifier compared all 423 tracked files selected for the core byte for byte with the checkout, checked the Android bridge, integration fields and wrappers, and counted 29 built-in skills.

The rebuild from `cc458c6` used no URL override. Re-running `packCore` and `packageDebug` removed 1,188,099 bytes of gaps between ZIP entries. All 122 entries have identical contents to the previous build with the GitHub default. Compared with the original build that required manual runtime selection, only `linux.shs.url` in `assets/runtime.json` changed. The core, Linux archive and instrumentation APK retained their SHA-256 values. See `phase2-hosted-rebuild-manifest.log` in the local verification cache.

Repeating the build from `5d9c971` without overrides produced a byte-for-byte identical signed APK. `verify_apk.py --expected-runtime-url` accepted the published URL, rejected the earlier APK with an empty default, and rejected an incorrect mirror URL. The 13 JVM tests, eight mobile Python tests and fresh ARM64 diagnostic passed again. See `phase2-hosted-repeat-build.log`, `phase2-hosted-repeat-verified.log` and `phase2-hosted-repeat-cold.log`.

A separate ELF scan checked the file offset and virtual address of each ARM64 load segment modulo 16 KiB. All eight segments across the three APK libraries and 4,222 segments across 1,822 guest binaries matched. This only checks the mapping offsets; execution on a 16 KiB Android kernel still requires a device test.

## Install and run

Use an **ARM64 Android 11+** test device. Allow **5 GB of free internal storage**, plus your model, projects and any original archive you keep on the device. Install only `app-debug.apk` for normal use. The other APK is for instrumentation. From the repository root with an authorized USB device:

```sh
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
```

1. Launch **SHS Code**. Use the private workspace or choose **Import folder** for a trusted project. Allow run notifications. Microphone access is optional and requested for the wake phrase. No Termux app, root account or system Python is required.
2. Leave **Linux runtime download URL** blank to use the GitHub release. The download starts when you save setup. To install from a local file or another server, choose a source below.
3. In **Model connection**, choose a provider and model. For offline work choose **gguf → Choose GGUF file**. Pick a trusted instruction model that fits device RAM and supports the tasks you need. The importer streams it into `/workspace` and supplies the resulting path. For online work enter the provider key, model ID and, where applicable, base URL. **universal** accepts compatible services and offers endpoint templates. Check vendor model availability. **mock** is the project's explicit diagnostic that requests a Python hello-world; it has no general inference capability.
4. Choose **Save & send test message**. The progress bar covers transfer and installation. Wait for the reply and choose **Go to chat**. **Save & start without testing** skips the provider greeting. If interrupted, return to Settings and save again to retry. A partial HTTP download resumes when the server supports ranges. Re-select a local document if its Android grant has expired.
5. After setup, local files, shell, history, memory, local tools and GGUF can run offline. External APIs, remote models, live messaging, searches and new downloads require their normal services. Settings saves restart Linux and end active programs. Use **Settings → Stop local engine** or the notification's **Stop engine** to finish.

### Runtime sources

- **Default:** `https://github.com/SHSLabs/SHS-Code/releases/download/v4.4.0-android/linux.shs`. The APK pins the size and SHA-256 in the artifact table above.
- **Local file:** transfer this build's `linux.shs` to the device without unpacking it, for example with `adb push android/generated/payload/linux.shs /sdcard/Download/linux.shs`. Tap **Choose linux.shs from device**. This also supports setup without internet when the APK, guest and model are already available.
- **USB development mirror:** run `python3 android/runtime/serve.py` on the build host. In another terminal run `adb reverse tcp:18765 tcp:18765`. Enter `http://127.0.0.1:18765/linux.shs` in **Linux runtime download URL**. The server binds to host loopback and serves only that file. After installation, stop it with Ctrl+C and remove the mapping with `adb reverse --remove tcp:18765`.
- **Alternate HTTPS mirror:** enter the complete file URL in Settings. For resume, serve the same bytes with `Range: bytes=N-`, `206`, `Content-Range` and identity encoding. Builds can override the default with `-PandroidRuntimeBaseUrl=https://host/path` or `SHS_ANDROID_RUNTIME_URL` (directory or URL ending in `/linux.shs`). The URL becomes public APK metadata; keep credentials out of it.

The downloader allows HTTPS and loopback HTTP, checks redirect destinations and ranges, retries transient errors, restarts a transfer if a server ignores the range, and rejects a mismatched length or SHA-256. Installation checks the archive digest and entry count, restores links last, and swaps staged directories with recovery on restart. `linux.shs` has 72,677 entries and 2,791,966,783 bytes of entry data; `core.shs` has 502 and 4,149,109 respectively. Version markers permit offline restart and core-only updates. A **Linux** upgrade replaces packages added inside the guest. Home and workspace are separate persistent directories. Clearing app data or uninstalling removes them.

## Using the native app

| Task | Route and behavior |
|---|---|
| Chat and review | **Chat → Ask first** is the default. Tool activity and supported streaming deltas appear inline. Other backends return complete messages. Review the full request in **Allow once / Deny**, reply to questions, or use **Stop** to cancel a foreground turn. One UTF-8 text attachment up to 64 KiB is supported on individual turns. |
| Change agents | Choose **SHS Code**, **Browser**, **Data analysis** or **Integrations** in Chat. Switching restores the conversation. Integrations adds mail, platform and planning tools. **Autonomous**, **Multi-agent**, **Team103** and **Detached** can run tools without confirmation. Start with two Team103 workers on a memory-constrained phone. |
| Run slash commands | Type a command directly in Chat or choose **Chat → Commands** or **History → Commands → Insert command**. Supply arguments and use the send icon. The console calls `app.cli._handle_slash` with the active agent/session. `/continue` requests review; `/bg` and `/team103` are autonomous. `/clear` clears console results; `/exit` returns to chat. |
| Inspect or resume work | **History** has Sessions, Commands, Runs, Tasks, Git, Diff, QA, Memory, Tools, Channels, Servers, Logs, Config and Help. Select a session, **Runs → Attach** for live output, or **Resume chat** for a finished run. Session export is available through `shscode-sessions`. Detached jobs still depend on the Linux service. |
| Edit projects | **Files** supports browsing, creation, line numbers, code keys, unsaved-change confirmation and atomic saves with stale-file checks for UTF-8 files up to 1 MiB. Use **Shell** for larger files and links. Folder import copies into `/workspace` or a separate subdirectory if occupied. **Settings → Export copy** creates a snapshot, skipping symlinks and `.sessions`. It includes models and any sensitive project files. It does not back up the full private home or chats. |
| Run programs | **Shell** opens persistent Bash. **Launch program** presents 17 commands, an argument field, option help and a separate interactive terminal with color, Ctrl+C, Ctrl+D, arrows, Esc and Tab. Quote multi-word arguments. One launcher program runs at a time alongside Bash. A separate CLI process has its own live state; use Commands for the current native conversation. |
| Configure models | **Settings** manages the primary profile, step budget, endpoint, keys and optional connections. Successful `/provider` and `/model` changes persist as a selection and apply to new programs. Close existing shells with Ctrl+D to inherit the new environment. Saving in Settings replaces that selection. Named CLI providers reference the core registry. Project configuration cannot replace the endpoint of the selected Android account. |
| Voice | **Chat** has system dictation, opt-in **Wake phrase** (“Hey SHS Code”) and read-aloud controls. Listening ends after one message, one minute or leaving Chat. Review text before sending. Recognition depends on installed Android speech services, may use the network, and needs offline language support for disconnected use. |

**Command coverage.** The running core supplies all 56 verbs and aliases. The inventory test compares the command list with the dispatch branches and the launcher with project scripts and launch files. The following are present in the signed core:

```text
/help /? /status /version /exit /quit /clear /new /sessions /branch /resume
/pause /stop /continue /checkpoint /history /files /search /context /compress
/tasks /task /tasks_bg /bg /retry /rollback /undo /plan /verify /team103
/model /models /provider /providers /profile /mode /config /settings /usage
/skills /skill /mcp /tools /channels /connectors /memory /remember /forget
/git /github /browser /project /env /doctor /log /debug
```

**Program coverage.** `SHSCode`, `shscode`, `python -m app`, `main.py`, `shscode-server`, `run_server.py`, `shscode-cron`, `shscode-multi`, `run_multi_agent.py`, `run_flow.py`, `shscode-sessions`, `shscode-channels`, `shscode-webhook`, `run_mcp.py`, `run_mcp_server.py`, `shscode-gateway` and `shscode-ssh`. For example, launch `shscode` with `--skin ares --max-steps 4` for an interactive CLI or `shscode-sessions` with `list`. Use **Show options on launch** for flags, including one-shot prompts, model, profile, session, continuation, detach, runs, attach, color and version where supported.

### Optional services and trust

- Normal chat communicates with Python over private JSON pipes. **History → Servers** starts the optional web server on `127.0.0.1:8765` or MCP on `127.0.0.1:8000`. Keep loopback binding. Check Shell for startup and use Ctrl+C to stop. Raw desktop server commands can bind all interfaces if launched manually without `--host 127.0.0.1`.
- **Show temporary server key** reveals a per-engine key, separate from provider credentials. Use `X-API-Key` for protected HTTP calls. WebChat at `/chat` accepts it in the key field. `/gui` and `/canvas` use `?api_key=...` in a private browser tab. Treat that URL as sensitive; restart Linux to rotate the key. Browser origin is set to `http://127.0.0.1:8765`. HTTP webhook routes have separate authentication requirements.
- **MCP client:** configure the paired base URL and key in **Settings → Connections → MCP client** when required. Use `/mcp add NAME sse BASE_URL`, `/mcp inspect NAME` and `/mcp remove NAME`. The HTTP client sends its optional key only for the paired HTTPS or loopback base and disables redirects on keyed calls. The core's `sse` transport uses SHS `/tools/list` and `/tools/call`. Use `/mcp add NAME stdio COMMAND ARGS` for a local JSON-RPC server or compatible adapter. Use only trusted tools.
- **Messaging:** configure **Settings → Connections**, save, then **History → Channels → Start in Shell**. Polling adapters use `shscode-gateway`; multiple names are accepted in Launch program. Slack inbound requires bot and app tokens. Signal requires a signal-cli REST service. WebChat, WhatsApp, Teams and Google Chat use the web server. Cloud callbacks need a trusted HTTPS relay that authenticates provider requests and restricts senders. Keep untrusted traffic away from the service: incoming messages can cause autonomous work. Configuration status alone does not establish connectivity or sender trust.
- **Storage and credentials:** Android Settings uses an AES-GCM key in Android Keystore, retains the Python secrets-store key across saves and disables Android backup. Resetting an unreadable profile loses access to secrets encrypted under that key. Files, shell history, CLI registries and credentials entered outside Settings have the core's normal storage behavior. The running engine and its children receive environment values. PRoot supplies filesystem translation and cannot isolate untrusted code. Only import trusted projects and enable necessary credentials. Keep service-account files outside exported projects. The restricted SSH launcher listens on `127.0.0.1:2222` and uses public keys in `~/.shscode/ssh/authorized_keys`.

## Build and verify

The module lives in `android/` alongside the Python code. Kotlin/Compose and a non-exported foreground service wrap a Debian bookworm AArch64 guest with the Termux PRoot executable and loader. This allows the regular Linux Python wheels, Bash, Git, Node and `apt` (`pkg` alias) to run under one app UID. The launcher's additional libraries are in `/opt/launcher`. The core lives in `/opt/shs`, home in `/home/shs`, and work in `/workspace`. The build uses `compileSdk 37`, `minSdk 30` and **`targetSdk 28`**. Android restricts execution of code extracted into app-private writable storage for targets 29+. The resulting Gradle warning is intentional. This is a sideloaded development build with legacy target behavior; it does not meet current Play target requirements. A distribution build needs an execution and policy review. OEM restrictions on child processes, tracing and background work can affect compatibility.

Build on Linux from a Git checkout. Use Python 3.11+, Git, `curl`, `tar`, `dpkg-deb`, `unzip`, `uv`, JDK 21, Android SDK platform 37, Build Tools 37.0.0 and platform-tools. Set `JAVA_HOME` and `ANDROID_HOME` and add their `bin` and `platform-tools` directories to `PATH`. Download dependencies on the first build. Gradle 9.8.0 is pinned in the wrapper; the verified run used the same locally cached distribution, AGP 9.3.3 and Kotlin Compose plugin 2.4.10. No Docker daemon or root is needed to prepare the guest.

If the ARM64 launchers are missing, run `python3 android/runtime/pack.py linux` from the repository root to generate them and a local guest. For the GitHub default, place the [published runtime](https://github.com/SHSLabs/SHS-Code/releases/download/v4.4.0-android/linux.shs) in `android/generated/payload/` before running Gradle. The commands below check the release digest before packing and the exact URL inside the signed APK afterward. For a custom build, use its digest and complete mirror URL, or omit `--expected-runtime-url` for a local-file build.

```sh
echo 'a8e347b4dbeb27212288c9ea16dcb33b2f2ca807609ca96148fcd88a9db7a5e0  android/generated/payload/linux.shs' | sha256sum -c - || exit 1
android/gradlew -p android --max-workers=1 --no-parallel --no-daemon \
  -Pkotlin.compiler.execution.strategy=in-process \
  '-Dorg.gradle.jvmargs=-Xmx1200m -Dfile.encoding=UTF-8 -XX:+UseSerialGC' \
  :app:packCore --rerun :app:packageDebug --rerun \
  :app:assembleDebug :app:assembleDebugAndroidTest :app:testDebugUnitTest --rerun
python3 android/runtime/verify_apk.py \
  --expected-runtime-url https://github.com/SHSLabs/SHS-Code/releases/download/v4.4.0-android/linux.shs \
  --instrumentation android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
```

`android/runtime/base.py` pins the Linux image, Node and launcher inputs by digest. `pack.py` installs 187 pinned Python requirements, a separate llama-cpp-python 0.3.19 wheel, 44 extra Debian packages and a headless browser. `packCore` uses `git ls-files` and current working files: add new source paths to Git before packing. A standalone `python3 android/runtime/pack.py core` refreshes the overlay and digest manifest. A rebuilt Linux archive may have a different hash even for the same versions. The packer selects the GitHub URL only for the published SHA-256. Other hashes require their own mirror or local file. The verified build used cached dependencies with Gradle `--offline`. Avoid parallel Gradle and emulated workloads on small hosts. Extract full guests on disk: the 512 MiB temporary filesystem on this host cannot fit one.

### Changes shared with the desktop core

The Android bridge uses the existing CLI handler and streaming agent. Optional task-local prompts connect approvals and questions to the active conversation. CLI overrides now precede the first configuration load, and completion lists the additional aliases already supported by the dispatcher. The mobile provider override keeps the selected account and its destination together. The shared MCP HTTP client supports a paired key, and inspection closes the connection even on failure.

Other shared changes include serialized access to a shared llama.cpp context after cancellation, bounded model calls for context summaries and risk analysis, Node execution via stdin, chart rendering, a remote Playwright option, delegated Gmail handling, image download validation and the AsyncSSH restricted shell. Unconfigured mail and image actions report a service error. See `git log 6c1b619..0a56e7d -- app tests` for the changes and regression tests.

## Verification record

Log names below refer to the local cache `~/.cache/shs-android/`. The tests and probes are committed; logs, third-party tools, models and generated payloads are local. Runs overlap, so the counts should not be added together.

| Environment | Result and scope | Evidence |
|---|---|---|
| Desktop Python before the URL rebuild | **1,016 passed, 3 skipped, 2 warnings.** Two non-Linux OpenShell cases skipped on Linux and the host lacked AsyncSSH. Warnings were a temporary test Fernet key and a non-default endpoint with a missing model. Compilation passed. | `phase2-final-host.log`, `tests/`, `android/runtime/test_mobile.py` |
| GitHub download on the host | The initial full download resumed at 1 MiB and matched the signed manifest's size and SHA-256. The rebuild matched those results and the saved release metadata. GitHub rate-limited the metadata API during the repeat check. Direct requests to the APK's URL returned `206` for the first and last MiB, both matching the local archive. All eight mobile Python tests passed on the initial build; URL selection, mirror and command inventory tests passed again on rebuild. | `phase2-release-asset.json`, `phase2-hosted-runtime.log`, `phase2-hosted-rebuild-ranges.log`, `android/runtime/test_mobile.py` |
| Android build / JVM | **Build successful; 13 passed, 0 skipped, 0 failed.** With the settings URL blank, `actualArchives` used a loopback URL in the test manifest, downloaded the full guest, installed it and restarted offline. Tests also covered range resume, rejection of bad digests and paths, local file input, interrupted swaps, independent upgrades, preserved data, editor, model import, endpoint validation, streaming, prompt queues and terminal styling. | `phase2-hosted-rebuild.log`, `android/app/build/test-results/testDebugUnitTest/TEST-org.shslab.shscode.RuntimeTest.xml`, `phase2-hosted-rebuild-verified.log` |
| Fresh ARM64 guest from artifacts | Verified both archive digests, extracted the signed APK's core and the matching Linux payload into a new guest, started the bridge and checked 56 commands and 17 program entries. The built-in diagnostic requested Python execution; approval produced `Hello from SHS Code!`. `/version`, interactive `uname -m` (`aarch64`) and clean shutdown passed. This uses a host extractor, PRoot and QEMU. | `phase2-hosted-rebuild-cold.log`, `android/runtime/probe.py --arm --cold` |
| Host and ARM64 bridge | Local authenticated streaming provider fixture, file attachment, reviewed Bash write, denial, question, cancel, checkpoint/branch/switch/resume, continuation approval, four agents in one conversation, multi-agent and Team103 reports, detached log attach, PTY persistence, nine panels, provider/model changes and all 56 command paths. The host also replayed the instrumentation diagnostic through approval and real Python output. | `phase2-final-pipe-host.log`, `phase2-final-pipe-arm.log`, `android/runtime/probe.py` |
| ARM64 interactive and offline | Interactive PTY with skin, model and profile, `/version`, quit, one-shot, `--no-color`, `--continue`, `--session`; authenticated HTTP and stdio MCP calls; two WebChat replies. Thirteen provider configurations constructed. Two concurrent requests shared a real llama.cpp model and each returned four tokens. | `phase2-final-arm.log`, `providers-android.log`, `phase2-offline-tests.log` |
| ARM64 services and tools | All 17 programs launched on help or list paths. Authenticated ASGI and three WebSockets, three HTML clients, secrets CRUD, MCP, five Git hosts, platform REST, Node, Python, local Git, editing, intelligence, planning, memory, session export, connectors, cron, metrics, PNG and HTML charts. | `phase2-services.log`, `web-tools-new.log`, `features.log`, `mcp-charts.log` |
| ARM64 selected pytest suites | Earlier broad run: 379 passed, two platform skips, one failed test that assumed the speech package was absent. Made the missing-backend test explicit; the installed keyword backend was tested separately. Reruns: 45 passed, 18 passed including real AsyncSSH loopback, 42 passed covering conversation, Gmail, image, voice and SSH, and 7 passed including cancellation, cold loading and model-hook isolation. SpeechRecognition emitted `aifc` and `audioop` deprecation warnings. | `armtests2.log`, `armvoice.log`, `ssh.log`, `phase2-extra.log`, `phase2-offline-tests.log` |
| ARM64 browser | Local Chromium failed to create a page under QEMU. ARM64 Playwright using a host browser passed navigation, typing, clicking, text, JavaScript, scrolling, tabs and a 7,289-byte JPEG. | `play5.log`–`play7.log`, `remote-latest.log`, `android/runtime/browser_probe.py` |

The command sweep exercises the real handler. For external, destructive or state-specific operations it includes help, idle, empty-project and missing-ID paths, e.g. `/github`, `/bg`, `/verify`, `/rollback`, `/undo`, `/retry`. The launcher sweep checks startup and option handling; it does not certify every flag combination or third-party action.

The small `stories260K.gguf` fixture (SHA-256 `270cba1bd5109f42d03350f60406024560464db173c0e387d91f0426d3bd256d`) demonstrates inference and concurrency only. It is separate from both artifacts. llama.cpp warned that its configured 8,192-token context exceeds this model's 2,048-token training context. Coding quality, long-context tool use, RAM demand and throughput depend on the chosen model and phone. The Google backend constructed successfully but its `google.generativeai` SDK emitted an end-of-support warning; live Gemini compatibility is unverified.

### Reproduce the probes

For desktop tests use an isolated Python environment with this project installed editable, test dependencies and `pyte`. Ensure `shscode` is on `PATH` for detached attach. The local run used `~/.cache/shs-audit/bin` first on `PATH`.

```sh
python -m compileall -q android/runtime app tests
python -m pytest -o addopts='' -q -rs tests android/runtime/test_mobile.py
python android/runtime/probe.py
```

For x86-64 Linux guest checks, run both packaging steps first. `probe.py --arm` uses `~/.cache/shs-android/guest`, a copy of `overlay`, disposable home/work directories, `host/usr/bin/qemu-aarch64-static` under the same cache and a **host** PRoot. Set `SHS_ANDROID_CACHE` to relocate the cache and `SHS_HOST_PROOT` to select an executable. Host PRoot commit `25dc6a3134891f98a79f57ce1c2c1b23ff15cad1` handled `statx` on bind mounts correctly; the old distro PRoot produced Git and Node filesystem errors. This tests the Linux userspace with the host kernel. Android uses its own packaged launcher and loader. The guest reported `aarch64`, Python 3.12.16, Node v22.24.0, Git 2.39.5 and apt 2.6.2; `pip check` found no broken requirements.

The reusable guest accumulated temporary files, Python bytecode and Fontconfig caches, including changes to four packaged cache files. The other 72,673 runtime entries and all 502 overlay entries matched the archives. For an independent check, run `--arm --cold` after verifying the APK. It reads the manifest and core from the APK, checks both SHA-256 values, extracts into an empty directory and runs the engine portion of the first-install diagnostic with no provider server. It needs the host emulation tools and about 3 GB of extra disk space. An optional command after `--cold` runs in that fresh guest instead of the diagnostic.

```sh
python3 android/runtime/probe.py --arm --cold
python3 android/runtime/probe.py --arm
python3 android/runtime/probe.py --arm python3 -u - web tools messaging chart local < android/runtime/parity.py
python3 android/runtime/probe.py --arm python3 -u - sessions < android/runtime/parity.py
python3 android/runtime/probe.py --arm python3 -u - integrations web launchers < android/runtime/parity.py
python3 android/runtime/probe.py --arm --gguf ~/.cache/shs-android/stories260K.gguf \
  python3 -u - interactive messaging providers < android/runtime/parity.py
python3 android/runtime/probe.py --arm python3 -m pytest -o addopts='' -q \
  /opt/shs/tests/test_conversation_services.py /opt/shs/tests/test_chat_regressions.py::test_gguf_cold_load
python android/runtime/browser_probe.py --host-browser
```

The last command also needs a matching host Playwright version and its Chromium install. The probe opens a disposable host browser on loopback. For the local guest browser test, omit `--host-browser`.

### Android instrumentation and remaining limits

`adb devices -l` listed no target. `/dev/kvm`, the SDK emulator and system images were absent. `DeviceTest.firstInstallAndTurn()` compiled and its signed APK was checked. It has **not executed on Android**. Use a fresh test profile with no saved app state and internet access for the default GitHub download:

```sh
adb install -r android/app/build/outputs/apk/debug/app-debug.apk
adb install -r -t android/app/build/outputs/apk/androidTest/debug/app-debug-androidTest.apk
adb shell am instrument -w \
  org.shslab.shscode.test/androidx.test.runner.AndroidJUnitRunner
```

For the USB mirror, follow the steps under **Runtime sources** and add `-e runtimeUrl http://127.0.0.1:18765/linux.shs` after `-w`.

The test drives setup with the diagnostic provider, Keystore load, the Linux process, one Python approval, `/version`, `uname -m`, activity recreation and service stop. Further device checks should exercise keyboard/insets and scrolling on a narrow display, folder import/export, microphone and speech services, actual notification behavior, switching apps during a run, cancellation and restart with the network off and a real GGUF model. Android may stop the service or its children under memory or battery pressure; reopen and resume from History. A foreground notification cannot guarantee uninterrupted execution.

| Constraint | Implication and available path |
|---|---|
| Chromium under emulation | `Browser.new_page: Target crashed` persisted with JIT disabled. Native handset behavior is unknown. Use **Connections → Playwright** with a trusted compatible Playwright 1.66 server (`wss://` or loopback `ws://` via a private tunnel). The remote browser sees page data. Static crawl has an HTTP fallback. |
| External services | Live model accounts, vendor quotas, cloud storage, Git hosts, issue trackers, FAL image generation, mail, OTLP collectors and third-party bot delivery were not exercised with personal credentials. Use a dedicated test account and the corresponding endpoint, repository, bucket or channel. Gmail uses a service account with authorized mailbox delegation; IMAP/SMTP is a separate channel. Missing Gmail/image setup returns an error. Local fixtures and imports establish only the scope recorded above. |
| Desktop and isolation features | The upstream desktop tray is scaffolded for macOS/Windows. Use Android's notification and native tabs here, and the matching desktop OS for a tray. An ordinary app lacks a local Docker daemon and privileged Linux namespace support. Use a trusted isolated Linux host via the SSH backend for those workloads. PRoot is not a security sandbox. |
| Distribution | This is a local, debuggable build for trusted testing. Keep the [SHS Code license](LICENSE) and [third-party notices](android/runtime/NOTICES.md) with the software. Review redistribution terms for the guest, Termux packages, browser and dependencies. Supply corresponding source, patches and build scripts as required by copyleft licenses; references alone are insufficient. Review any separately chosen model license. This rebuild used the existing GitHub runtime asset. No push, release signing or asset replacement was performed. |
