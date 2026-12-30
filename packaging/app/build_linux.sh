#!/usr/bin/env bash
# 构建 Linux 独立应用包（tar.gz + AppImage）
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
    x86_64|amd64) ARCH="x86_64" ;;
    aarch64|arm64) ARCH="arm64" ;;
    *) ARCH="$RAW_ARCH" ;;
esac

echo "==> Building GTClient ${VERSION} (linux-${ARCH})"
mkdir -p "$ASSETS_DIR" "$RELEASE_DIR"

"$PYTHON_BIN" "$SCRIPT_DIR/generate_icon.py" "$ASSETS_DIR"

(
    cd "$REPO_ROOT"
    "$PYTHON_BIN" -m PyInstaller --noconfirm --clean \
        --distpath "$DIST_DIR" \
        --workpath "$REPO_ROOT/build/pyinstaller-linux" \
        "$SCRIPT_DIR/gtclient.spec"
)

APP_OUT="$DIST_DIR/GTClient"
cp -f "$SCRIPT_DIR/uninstall_linux.sh" "$APP_OUT/uninstall.sh"
chmod +x "$APP_OUT/uninstall.sh"
TAR_FILE="$RELEASE_DIR/GTClient-${VERSION}-linux-${ARCH}.tar.gz"
rm -f "$TAR_FILE"
tar -C "$DIST_DIR" -czf "$TAR_FILE" GTClient
echo "==> Output: $TAR_FILE"

if command -v appimagetool >/dev/null 2>&1; then
    APPDIR="$REPO_ROOT/build/GTClient.AppDir"
    rm -rf "$APPDIR"
    mkdir -p "$APPDIR/usr/bin"
    cp -a "$APP_OUT"/. "$APPDIR/usr/bin/"
    cp -f "$ASSETS_DIR/gtclient.png" "$APPDIR/gtclient.png"
    ln -sf "gtclient.png" "$APPDIR/.DirIcon"

    cat > "$APPDIR/AppRun" <<'EOF'
#!/bin/sh
HERE="$(dirname "$(readlink -f "$0")")"
exec "$HERE/usr/bin/GTClient" "$@"
EOF
    chmod +x "$APPDIR/AppRun"

    cat > "$APPDIR/GTClient.desktop" <<EOF
[Desktop Entry]
Type=Application
Name=GTClient
Comment=Green Tracker Client
Exec=GTClient
Icon=gtclient
Categories=Utility;Science;
Terminal=false
EOF

    APPIMAGE_FILE="$RELEASE_DIR/GTClient-${VERSION}-linux-${ARCH}.AppImage"
    rm -f "$APPIMAGE_FILE"
    ARCH="$RAW_ARCH" appimagetool --no-appstream "$APPDIR" "$APPIMAGE_FILE"
    echo "==> Output: $APPIMAGE_FILE"
else
    echo "==> Note: appimagetool not found; skipped .AppImage"
fi

"$PYTHON_BIN" "$SCRIPT_DIR/set_version.py" --checksums "$RELEASE_DIR"
echo "==> Linux packaging complete."
