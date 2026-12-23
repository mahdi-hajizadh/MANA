#!/usr/bin/env bash
# One-click local release build script for Mana v1.0 on Linux (x86_64).
#
# Steps:
#   1. Verify required Tauri Linux system dependencies via pkg-config.
#   2. Build standalone Python sidecar via packaging/build_sidecar.py.
#   3. Install frontend deps (npm ci) and run `npm run build`.
#   4. Run `npx tauri build --bundles deb,appimage` to produce .deb & .AppImage.

set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
APP_DIR="${ROOT}/app"
BUNDLE_DIR="${APP_DIR}/src-tauri/target/release/bundle"

echo "=== Building Mana v1.0 (Linux) ==="

# Prefer local .venv Python when available
if [[ -x "${ROOT}/.venv/bin/python" ]]; then
  PYTHON="${ROOT}/.venv/bin/python"
elif command -v python3 >/dev/null 2>&1; then
  PYTHON="$(command -v python3)"
else
  echo "[ERROR] python3 not found. Install Python 3.12+ or create .venv." >&2
  exit 1
fi
echo "Using Python: ${PYTHON}"

# Check core build commands
for cmd in node npm cargo rustc pkg-config; do
  if ! command -v "${cmd}" >/dev/null 2>&1; then
    echo "[ERROR] Required command '${cmd}' not found in PATH." >&2
    exit 1
  fi
done

# Check required Tauri v2 Linux system libraries
MISSING_DEPS=()
for pkg in webkit2gtk-4.1 gtk+-3.0 alsa; do
  if ! pkg-config --exists "${pkg}"; then
    MISSING_DEPS+=("${pkg}")
  fi
done

if (( ${#MISSING_DEPS[@]} > 0 )); then
  echo "[ERROR] Missing required Linux development libraries: ${MISSING_DEPS[*]}" >&2
  echo "Install them on Ubuntu/Debian with:" >&2
  echo "  sudo apt-get update && sudo apt-get install -y \\" >&2
  echo "    libwebkit2gtk-4.1-dev libgtk-3-dev libayatana-appindicator3-dev \\" >&2
  echo "    librsvg2-dev libasound2-dev patchelf pkg-config" >&2
  exit 1
fi

for opt_pkg in ayatana-appindicator3-0.1 librsvg-2.0; do
  if ! pkg-config --exists "${opt_pkg}"; then
    echo "[WARN] Recommended library '${opt_pkg}' not found via pkg-config." >&2
  fi
done

# Step 1: Build standalone sidecar binary for Tauri externalBin
echo ""
echo "[1/3] Building standalone sidecar..."
"${PYTHON}" "${ROOT}/packaging/build_sidecar.py"

# Step 2: Install frontend dependencies and build
echo ""
echo "[2/3] Building frontend..."
cd "${APP_DIR}"
if [[ -f "${APP_DIR}/package-lock.json" ]]; then
  npm ci
else
  npm install
fi
npm run build

# Step 3: Build Tauri Linux bundles (.deb and .AppImage)
echo ""
echo "[3/3] Building Tauri installers (deb, appimage)..."
if [[ -x node_modules/.bin/tauri ]]; then
  npx tauri build --bundles deb,appimage
else
  npx --yes @tauri-apps/cli@2 build --bundles deb,appimage
fi

echo ""
echo "=== Mana v1.0 Linux installers ready ==="
for sub in deb appimage; do
  if [[ -d "${BUNDLE_DIR}/${sub}" ]]; then
    find "${BUNDLE_DIR}/${sub}" -maxdepth 1 -type f -print | sort | sed 's/^/  - /'
  fi
done
