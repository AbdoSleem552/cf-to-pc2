#!/usr/bin/env bash
set -euo pipefail

cd "$(dirname "$0")"

VERSION="${1:-v1.0.0}"
SKIP_TESTS="${SKIP_TESTS:-0}"

VERSION="$(echo "$VERSION" | xargs)"
if [[ -z "$VERSION" ]]; then
  VERSION="v1.0.0"
fi
if [[ "$VERSION" != v* ]]; then
  VERSION="v$VERSION"
fi

if [[ "$SKIP_TESTS" != "1" ]]; then
  echo "[1/4] Running ruff lint..."
  python3 -m ruff check ai_bridge python_app pc2_bridge tests

  echo "[2/4] Running mypy typecheck..."
  python3 -m mypy ai_bridge python_app pc2_bridge

  echo "[3/4] Running extension and pytest suites..."
  node --test tests/extension/test_extension_utils.js
  if command -v xvfb-run >/dev/null 2>&1 && [[ -z "${DISPLAY:-}" ]]; then
    xvfb-run -a python3 -m pytest -v
  else
    python3 -m pytest -v
  fi
fi

echo "[4/4] Building single-file Linux binary ($VERSION) with PyInstaller..."
python3 -m PyInstaller --version >/dev/null

rm -rf build
python3 -m PyInstaller --noconfirm --clean --windowed --onefile --name cf-to-pc2 \
  --icon "assets/app_icon.png" \
  --hidden-import=dearpygui \
  --collect-binaries dearpygui \
  --add-data "prompts:prompts" \
  --add-data "assets:assets" \
  python_app/main.py

BIN_PATH="dist/cf-to-pc2"
if [[ ! -f "$BIN_PATH" ]]; then
  echo "Expected binary not found at $BIN_PATH" >&2
  exit 1
fi
chmod +x "$BIN_PATH"

if [[ ! -f "dist/config.json" && -f "config.example.json" ]]; then
  cp config.example.json dist/config.json
fi

STAGE_DIR="dist/release_stage"
rm -rf "$STAGE_DIR"
mkdir -p "$STAGE_DIR"
cp "$BIN_PATH" "$STAGE_DIR/cf-to-pc2"
chmod +x "$STAGE_DIR/cf-to-pc2"
if [[ -f "config.example.json" ]]; then cp config.example.json "$STAGE_DIR/config.json"; fi
if [[ -d "extension" ]]; then cp -r extension "$STAGE_DIR/extension"; fi
if [[ -f "README.md" ]]; then cp README.md "$STAGE_DIR/README.md"; fi

TAR_PATH="dist/cf-to-pc2-${VERSION}-linux.tar.gz"
tar -czf "$TAR_PATH" -C "$STAGE_DIR" .
rm -rf "$STAGE_DIR"

if [[ -d "extension" ]]; then
  python3 -m zipfile -c "dist/extension.zip" extension
fi

echo "Build succeeded: $BIN_PATH"
echo "Release archive: $TAR_PATH"
