# Embedded software (local development build)

SHS-Code © SHS Lab. See /opt/shs/LICENSE. No Termux application, Google account or separate Python install required.

* PRoot 5.1.107.105, © STMicroelectronics and contributors, GPL-2.0, https://github.com/termux/proot/tree/v5.1.107.105. Termux packages, recipes and patches: https://github.com/termux/termux-packages/tree/master/packages (proot, libandroid-shmem 0.7, libtalloc 2.6.0). See /opt/launcher for licence texts. These are separate, unmodified executables/libraries.
* Debian bookworm arm64 via Docker Official Image python:3.12.16-bookworm. https://github.com/docker-library/python/tree/3d7e95597e56a415d9e4abc0f15877e005d2cb2e/3.12/bookworm. See /usr/share/doc/*/copyright, /usr/share/common-licenses, /var/lib/dpkg/status and /opt/shs/debian.json for additional packages. Sources: https://sources.debian.org/ and https://snapshot.debian.org/.
* Node.js 22.24.0 https://nodejs.org/dist/v22.24.0/ (licence in /usr/local/LICENSE), Python package licences in /usr/local/lib/python3.12/site-packages/*.dist-info, versions in requirements.lock, plus llama-cpp-python 0.3.19 (MIT, https://github.com/abetlen/llama-cpp-python).
* Chrome for Testing headless shell 161.0.8219.4 includes ABOUT and LICENSE.headless_shell under /opt/browsers. AndroidX and Kotlin are Apache-2.0 (see /usr/share/common-licenses/Apache-2.0).

Before any redistribution review all terms and supply corresponding source, patches and build scripts for copyleft components. These references alone are not a source offer.
