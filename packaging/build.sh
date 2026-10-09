#!/usr/bin/env bash
# 一键构建所有分发产物到 dist/
#
#   ./build.sh                 版本取 git describe，回退 1.0.0
#   VERSION=1.2.3 ./build.sh
#   ./build.sh --ref v2026.1009        从指定 git ref 导出源码构建
#   ./build.sh --allow-dirty           工作区有未提交改动也继续（默认拒绝）
#
# 产物：
#   dist/gtclient_<ver>_all.deb              Debian 系：sudo dpkg -i
#   dist/gtclient-<ver>-linux.tar.gz         通用 Linux：解压后 ./install.sh
#   dist/gtclient-<ver>-windows.zip          Windows：解压后 install.ps1
set -euo pipefail

APP_NAME="gtclient"
SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/.." && pwd)"
DIST_DIR="$REPO_ROOT/dist"

ALLOW_DIRTY=0
GIT_REF=""
while [[ $# -gt 0 ]]; do
    case "$1" in
        --ref)          GIT_REF="$2"; shift 2 ;;
        --allow-dirty)  ALLOW_DIRTY=1; shift ;;
        -h|--help)      sed -n '2,13p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 2 ;;
    esac
done

VERSION="${VERSION:-}"
if [[ -z "$VERSION" ]]; then
    VERSION="$(git -C "$REPO_ROOT" describe --tags --abbrev=0 2>/dev/null || true)"
    VERSION="${VERSION#v}"
    VERSION="${VERSION:-1.0.0}"
fi

die() { printf '\033[1;31m错误:\033[0m %s\n' "$*" >&2; exit 1; }

# 发布产物必须能从一个提交复现：先提交再构建，否则包里的内容在 git 里找不到
# tests/ 与 doc/ 会被 EXCLUDES 排除、不进包，故不计入脏检查
dirty="$(git -C "$REPO_ROOT" status --porcelain \
    | grep -vE '(^| )(tests|doc)/' || true)"
if [[ "$ALLOW_DIRTY" != "1" && -n "$dirty" ]]; then
    printf '%s\n' "$dirty" >&2
    die "工作区有未提交改动，拒绝构建（产物需与提交一一对应）。
  处理：提交并推送后再构建；确认无影响时加 --allow-dirty 绕过。"
fi

# 默认用版本对应的 tag，没有就退回 HEAD
if [[ -z "$GIT_REF" ]]; then
    if git -C "$REPO_ROOT" rev-parse --verify --quiet "v${VERSION}^{commit}" >/dev/null; then
        GIT_REF="v${VERSION}"
    else
        GIT_REF="HEAD"
    fi
fi
git -C "$REPO_ROOT" rev-parse --verify --quiet "${GIT_REF}^{commit}" >/dev/null \
    || die "git ref 不存在: $GIT_REF"

# 从 git 导出源码：天然不含 .env、dist、__pycache__ 等未入库文件
SOURCE_DIR="$(mktemp -d)"
trap 'rm -rf "$SOURCE_DIR"' EXIT
git -C "$REPO_ROOT" archive --format=tar "$GIT_REF" | tar -C "$SOURCE_DIR" -xf -

EXCLUDES=(
    --exclude=./.git --exclude=./tests --exclude=./doc
    --exclude=./dist --exclude=./build --exclude=./.pytest_cache
    --exclude=./.venv --exclude=./.cache --exclude=./.env
    --exclude=__pycache__ --exclude='*.pyc' --exclude='*.pyo'
)

stage_payload() {   # $1 = 目标目录
    local target="$1"
    mkdir -p "$target"
    tar -C "$SOURCE_DIR" "${EXCLUDES[@]}" -cf - . | tar -C "$target" -xf -
}

echo "==> 版本: $VERSION"
echo "==> 源码来源: $GIT_REF ($(git -C "$REPO_ROOT" rev-parse --short "$GIT_REF"))"
mkdir -p "$DIST_DIR"

# ---------------------------------------------------------------- Linux 通用包
LINUX_STAGE="$DIST_DIR/stage/${APP_NAME}-${VERSION}"
rm -rf "$LINUX_STAGE"
stage_payload "$LINUX_STAGE"
cat > "$LINUX_STAGE/install.sh" <<'EOF'
#!/bin/sh
exec "$(dirname "$0")/packaging/linux/install.sh" "$@"
EOF
cat > "$LINUX_STAGE/uninstall.sh" <<'EOF'
#!/bin/sh
exec "$(dirname "$0")/packaging/linux/uninstall.sh" "$@"
EOF
chmod +x "$LINUX_STAGE/install.sh" "$LINUX_STAGE/uninstall.sh"
tar -C "$DIST_DIR/stage" -czf \
    "$DIST_DIR/${APP_NAME}-${VERSION}-linux.tar.gz" "${APP_NAME}-${VERSION}"
echo "==> 产出: $DIST_DIR/${APP_NAME}-${VERSION}-linux.tar.gz"

# ---------------------------------------------------------------- Windows 包
WIN_STAGE="$DIST_DIR/stage/${APP_NAME}-${VERSION}-win"
rm -rf "$WIN_STAGE"
stage_payload "$WIN_STAGE"
cat > "$WIN_STAGE/install.ps1" <<'EOF'
& "$PSScriptRoot\packaging\windows\install.ps1" -SourceDir $PSScriptRoot @args
EOF
cat > "$WIN_STAGE/uninstall.ps1" <<'EOF'
& "$PSScriptRoot\packaging\windows\uninstall.ps1" @args
EOF
ZIP_FILE="$DIST_DIR/${APP_NAME}-${VERSION}-windows.zip"
rm -f "$ZIP_FILE"
if command -v zip >/dev/null 2>&1; then
    (cd "$DIST_DIR/stage" && zip -qr "$ZIP_FILE" "${APP_NAME}-${VERSION}-win")
else
    # 没有 zip 时退回 Python 标准库，保证一定能出包
    (cd "$DIST_DIR/stage" && python3 -m zipfile -c "$ZIP_FILE" "${APP_NAME}-${VERSION}-win")
fi
echo "==> 产出: $ZIP_FILE"

# ---------------------------------------------------------------- deb 包
VERSION="$VERSION" SOURCE_DIR="$SOURCE_DIR" bash "$SCRIPT_DIR/linux/build_deb.sh"

echo ""
echo "全部产物已生成于: $DIST_DIR"
ls -lh "$DIST_DIR" | tail -n +2
