# SHS-Code 4.5.0 — local builds

**2026-12-31 · Slices 15–16 · Local builds only**

This release adds named provider profiles, native Responses streaming, a persistent Linux terminal and live multi-agent role previews. The workspace now keeps up to 20 text snapshots per path and checks for conflicts before applying changes. Session resume, first-commit diffs, QA reporting and narrow-screen navigation have also been fixed. See [New features](NEW-FEATURES.md) and the [changelog](changelog/CHANGELOG.md).

## Local artifacts

Look in `release/` for the versioned files below. From that directory, run `sha256sum -c SHA256SUMS-4.5.0` on Linux before using them. The manifest covers this build only, not prior releases or the separate Android guest.

| File | Purpose |
| --- | --- |
| `shscode-gui-linux-4.5.0` | Standalone Linux x86-64 desktop host |
| `shscode-4.5.0-py3-none-any.whl` | Python package for Python 3.11+ with dependencies installed separately by pip |
| `shscode-android-arm64-4.5.0-debug.apk` | Android ARM64 debug app |
| `shscode-android-arm64-4.5.0-androidTest.apk` | Android instrumentation tests for the debug app |
| `shscode-gui-windows-4.5.0-build-kit.zip` | Windows GUI sources, PowerShell wrapper and Inno Setup configuration |
| `shscode-gui-macos-4.5.0-build-kit.zip` | macOS GUI sources, shell wrapper and package signing configuration |

Slice 16 rebuilt only the Linux GUI. The wheel, Android APKs and both build kits remain unchanged from Slice 15 and predate the Astra routing fix. On those builds, select Responses explicitly and use a supported non-default thinking level for Astra.

## Linux desktop

`shscode-gui-linux-4.5.0` (92,680,624 bytes) · SHA-256 `a452ca1fecbbc9be7c7aa4f4ad9de386b2965419a00c13b2b37a715068ed75ec`

From a trusted project directory, run the Linux x86-64 executable by path. It serves the GUI on `127.0.0.1:8765` and opens the default browser, not an embedded WebView. For headless use, add `--no-browser` and open `http://127.0.0.1:8765/gui` manually. Use `--port` to choose another port. Stop the host with Ctrl+C. Keep it on loopback: by default the terminal runs with your permissions and no server API key is set.

The executable bundles Python, the GUI and built-in skills. Git history requires a Git workspace; opening that panel outside a repository can return an error. Browser automation needs a compatible browser installation. Provider credentials and optional integrations must be configured separately. The Linux build is unsigned.

## Android

The Android application ID is `org.shslab.shscode`, version `4.5.0-android.2` (code 2). It targets ARM64 devices running Android 11 or newer. This is a sideload-only development configuration, not a Play Store release. The legacy target SDK 28 is deliberate for the extracted Linux tools.

The new Python core is embedded; the Linux guest is separate. First setup needs the pinned `linux.shs` (982,514,782 bytes) via the configured download or local file picker. Its unchanged SHA-256 is `a8e347b4dbeb27212288c9ea16dcb33b2f2ca807609ca96148fcd88a9db7a5e0`. The older runtime URL identifies the guest, not the app version. An in-place upgrade requires the same signing certificate; back up work before changing installations. No device was connected and this host lacks KVM, so install, launch and on-device instrumentation remain untested.

## Windows and macOS build kits

These ZIPs contain GUI source, native build configuration and a dry-run installer preview, **not** executable installers. Extract on the matching OS, activate a Python 3.11+ virtual environment and run `python -m pip install ".[desktop]"` from the extracted root. Use `python desktop/build.py --target gui` for a local build without the installer signing workflow.

| Target | Preview on the target host | Requirements for a signed installer |
| --- | --- | --- |
| Windows | `./desktop/build.ps1 -SignedInstaller -DryRun` in PowerShell | Windows SDK SignTool, Inno Setup `ISCC` on PATH and `SHSCODE_WIN_CERT_SHA1` set to the signing certificate thumbprint |
| macOS | `bash desktop/build.sh --platform macos --signed-installer --dry-run` | `codesign`, `productbuild`, `pkgutil` and Keychain identities named by `SHSCODE_MAC_APP_IDENTITY` and `SHSCODE_MAC_INSTALLER_IDENTITY` |

Remove the dry-run flag to build and verify on the matching host. Expected outputs are `shscode-gui-windows-4.5.0-setup.exe` and `shscode-gui-macos-4.5.0.pkg` in `release/`. Native compilation, signing, macOS notarization and installation were not performed here.

## Verification scope

The 52 focused tests for packaging, entry points, identity, GUI workflows and the Android Python bridge passed on Linux. An isolated wheel installation reported `SHS Code v4.5.0`. Both native build kits were unpacked and their signing previews reproduced on Linux without signing credentials.

[Slice 18 verification](TEST-REPORT.md) recorded 1,118 source tests passed, 3 skipped and 9 additional Android Python bridge tests passed. Chromium exercised all 16 panels on both the source launcher and the existing Linux executable. A live CLI task completed through the configured Astra proxy alias; direct vendor access, a provider matrix and device acceptance remain unverified. These packages predate the Slice 17 audit fixes and were not rebuilt in Slice 18. See [LICENSE](LICENSE) and [NOTICE](NOTICE) for distribution requirements.
