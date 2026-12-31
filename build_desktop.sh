#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# SHS Code Desktop Builder
# Compiles the GUI into a standalone executable for Linux, macOS, or Windows.
# Usage:
#   bash build_desktop.sh              # auto-detect current platform
#   bash build_desktop.sh --gui        # package the local /gui browser host (install .[desktop])
#   bash build_desktop.sh --gui --dry-run
#   bash build_desktop.sh --flet       # build Flet GUI (default)
#   bash build_desktop.sh --cli        # build CLI only (PyInstaller, no GUI)
#   bash build_desktop.sh --onedir     # one-folder output (faster cold start)
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

cd "$(dirname "$0")"
VERSION=$(python3 -c 'from app import __version__; print(__version__)')
MODE=""
BUNDLE="onefile"
NATIVE_TARGET=""
DRY_RUN="false"

for arg in "$@"; do
  case "$arg" in
    --cli)       MODE="cli" ;;
    --flet)      MODE="flet" ;;
    --gui)       NATIVE_TARGET="gui" ;;
    --native)    NATIVE_TARGET="gui" ;;
    --companion) NATIVE_TARGET="windows-hub" ;;
    --dry-run)   DRY_RUN="true" ;;
    --onedir)    BUNDLE="onedir" ;;
  esac
done

if [[ -n "$NATIVE_TARGET" || "$DRY_RUN" == "true" ]]; then
  NATIVE_ARGS=(--target "${NATIVE_TARGET:-${MODE:-gui}}")
  [[ "$BUNDLE" == "onedir" ]] && NATIVE_ARGS+=(--onedir)
  [[ "$DRY_RUN" == "true" ]] && NATIVE_ARGS+=(--dry-run)
  exec python3 desktop/build.py "${NATIVE_ARGS[@]}"
fi
MODE="${MODE:-flet}"

# ── detect OS ────────────────────────────────────────────────────────────────
OS="linux"
EXT=""
case "$(uname -s 2>/dev/null || echo Windows)" in
  Darwin)  OS="macos" ;;
  MINGW*|MSYS*|CYGWIN*|Windows*) OS="windows"; EXT=".exe" ;;
esac

ARCH="$(uname -m 2>/dev/null || echo amd64)"
OUT_NAME="shscode-v${VERSION}-${OS}-${ARCH}${EXT}"
RELEASE_DIR="release"
mkdir -p "$RELEASE_DIR"

echo "════════════════════════════════════════════"
echo " SHS Code Desktop Builder v${VERSION}"
echo " Platform : $OS / $ARCH"
echo " Mode     : $MODE"
echo " Bundle   : $BUNDLE"
echo "════════════════════════════════════════════"

# ── install build deps ───────────────────────────────────────────────────────
echo "[1/4] Checking build dependencies…"
pip install --quiet pyinstaller

if [[ "$MODE" == "flet" ]]; then
  pip install --quiet flet
  ENTRY="app/desktop/main.py"
  EXTRA_FLAGS="--collect-all flet --collect-all flet_core"
  WINDOW_FLAGS="--windowed"
else
  ENTRY="main.py"
  EXTRA_FLAGS=""
  WINDOW_FLAGS=""
fi

# ── icon (optional) ──────────────────────────────────────────────────────────
ICON_FLAG=""
if [[ -f "assets/icon.ico" && "$OS" == "windows" ]]; then
  ICON_FLAG="--icon=assets/icon.ico"
elif [[ -f "assets/icon.icns" && "$OS" == "macos" ]]; then
  ICON_FLAG="--icon=assets/icon.icns"
elif [[ -f "assets/icon.png" ]]; then
  ICON_FLAG="--icon=assets/icon.png"
fi

# ── run PyInstaller ──────────────────────────────────────────────────────────
echo "[2/4] Running PyInstaller…"

BUNDLE_FLAG="--${BUNDLE}"

# shellcheck disable=SC2086
python3 -m PyInstaller \
  $BUNDLE_FLAG \
  $WINDOW_FLAGS \
  $ICON_FLAG \
  --name "$OUT_NAME" \
  --distpath "$RELEASE_DIR" \
  --workpath build/_pyinstaller \
  --specpath build \
  --noconfirm \
  --clean \
  --paths "$PWD" \
  --collect-data app \
  --add-data "$PWD/LICENSE:." \
  --add-data "$PWD/NOTICE:." \
  --collect-all tenacity \
  --collect-all pydantic \
  $EXTRA_FLAGS \
  "$ENTRY" 2>&1 | tail -20

# ── compress ─────────────────────────────────────────────────────────────────
echo "[3/4] Packaging…"
if [[ "$BUNDLE" == "onefile" ]]; then
  BIN="$RELEASE_DIR/$OUT_NAME"
  if [[ "$OS" == "windows" ]]; then
    python3 -c "
import zipfile, os
z = zipfile.ZipFile('$RELEASE_DIR/$OUT_NAME.zip','w',zipfile.ZIP_DEFLATED)
z.write('$BIN', os.path.basename('$BIN'))
z.close()
print('Zipped: $RELEASE_DIR/$OUT_NAME.zip')
"
  else
    tar -czf "$RELEASE_DIR/${OUT_NAME}.tar.gz" -C "$RELEASE_DIR" "$OUT_NAME"
    echo "Archived: $RELEASE_DIR/${OUT_NAME}.tar.gz"
  fi
else
  echo "One-dir output: $RELEASE_DIR/$OUT_NAME/"
fi

# ── done ─────────────────────────────────────────────────────────────────────
echo "[4/4] Done."
echo ""
echo "════════════════════════════════════════════"
echo " Build complete!"
echo ""
if [[ "$BUNDLE" == "onefile" ]]; then
  echo " Executable : $RELEASE_DIR/$OUT_NAME"
  echo " Archive    : $RELEASE_DIR/${OUT_NAME}.tar.gz (or .zip)"
else
  echo " Output dir : $RELEASE_DIR/$OUT_NAME/"
fi
echo ""
echo " Run it:"
if [[ "$OS" == "windows" ]]; then
  echo "   .\\$RELEASE_DIR\\$OUT_NAME"
else
  echo "   ./$RELEASE_DIR/$OUT_NAME"
fi
echo "════════════════════════════════════════════"

# ── OS-specific notes ────────────────────────────────────────────────────────
cat <<'NOTES'

────────────────────────────────────────────────────────
 PLATFORM SETUP NOTES
────────────────────────────────────────────────────────

 LINUX
   chmod +x release/shscode-*-linux-*
   ./release/shscode-*-linux-*

 macOS
   chmod +x release/shscode-*-macos-*
   ./release/shscode-*-macos-*
   # If Gatekeeper blocks it:
   xattr -cr ./release/shscode-*-macos-*

 WINDOWS
   Double-click the .exe  OR  run in PowerShell:
   .\release\shscode-*-windows-*.exe
   # If SmartScreen warns: click "More info" → "Run anyway"
   # To sign the exe (removes warning permanently):
   signtool sign /fd SHA256 /a release\shscode-*.exe

────────────────────────────────────────────────────────
 CROSS-COMPILE (build all 3 from one machine)
────────────────────────────────────────────────────────
 PyInstaller cannot cross-compile. To build all 3:
   • Linux binary  → run this script on Linux / WSL
   • macOS binary  → run on a Mac (or GitHub Actions macOS runner)
   • Windows .exe  → run on Windows (or Wine with PyInstaller)
 Upload all 3 to GitHub Releases manually.
────────────────────────────────────────────────────────
NOTES
