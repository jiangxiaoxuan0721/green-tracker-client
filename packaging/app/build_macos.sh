#!/usr/bin/env bash
# 构建 macOS 独立应用包（.app -> .dmg + .zip）
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"
ASSETS_DIR="$SCRIPT_DIR/assets"
DIST_DIR="$REPO_ROOT/dist"
RELEASE_DIR="$DIST_DIR/release"
PYTHON_BIN="${PYTHON_BIN:-python3}"

VERSION="${VERSION:-$("$PYTHON_BIN" -c "import sys; sys.path.insert(0, '$REPO_ROOT'); import version; print(version.APP_VERSION)")}"
VERSION="${VERSION#v}"
RAW_ARCH="$(uname -m)"
case "$RAW_ARCH" in
    arm64|aarch64) ARCH="arm64" ;;
    x86_64|amd64) ARCH="x64" ;;
    *) ARCH="$RAW_ARCH" ;;
esac

echo "==> Building GTClient ${VERSION} (macos-${ARCH})"
mkdir -p "$ASSETS_DIR" "$RELEASE_DIR"

"$PYTHON_BIN" "$SCRIPT_DIR/generate_icon.py" "$ASSETS_DIR"

(
    cd "$REPO_ROOT"
    "$PYTHON_BIN" -m PyInstaller --noconfirm --clean \
        --distpath "$DIST_DIR" \
        --workpath "$REPO_ROOT/build/pyinstaller-macos" \
        "$SCRIPT_DIR/gtclient.spec"
)

APP_BUNDLE="$DIST_DIR/GTClient.app"
if [[ ! -d "$APP_BUNDLE" ]]; then
    echo "错误: 未找到 $APP_BUNDLE" >&2
    exit 1
fi

ZIP_FILE="$RELEASE_DIR/GTClient-${VERSION}-macos-${ARCH}.zip"
rm -f "$ZIP_FILE"
ditto -c -k --keepParent "$APP_BUNDLE" "$ZIP_FILE"
echo "==> Output: $ZIP_FILE"

DMG_STAGE="$REPO_ROOT/build/dmg-stage"
rm -rf "$DMG_STAGE"
mkdir -p "$DMG_STAGE"
cp -R "$APP_BUNDLE" "$DMG_STAGE/"
ln -s /Applications "$DMG_STAGE/Applications"
cp -f "$SCRIPT_DIR/uninstall_macos.sh" "$DMG_STAGE/Uninstall GTClient.command"
chmod +x "$DMG_STAGE/Uninstall GTClient.command"

DMG_FILE="$RELEASE_DIR/GTClient-${VERSION}-macos-${ARCH}.dmg"
rm -f "$DMG_FILE"
hdiutil create -volname "GTClient" -srcfolder "$DMG_STAGE" -ov -format UDZO "$DMG_FILE"
echo "==> Output: $DMG_FILE"

"$PYTHON_BIN" "$SCRIPT_DIR/set_version.py" --checksums "$RELEASE_DIR"
echo "==> macOS packaging complete."
