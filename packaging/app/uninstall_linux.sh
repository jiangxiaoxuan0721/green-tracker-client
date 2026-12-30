#!/usr/bin/env bash
# 卸载绿意追踪客户端软件（GTClient）Linux 独立应用
#
#   ./uninstall_linux.sh                 卸载应用、快捷方式与缓存，保留配置与采集数据
#   ./uninstall_linux.sh --appimage PATH 同时删除指定的 AppImage 文件
#   ./uninstall_linux.sh --purge         同时删除用户配置目录
#   ./uninstall_linux.sh --purge-data    同时删除本地采集数据
#   ./uninstall_linux.sh --dry-run       仅预览将要删除的路径
#   ./uninstall_linux.sh -y              非交互模式直接执行
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
INSTALL_DIRS=()
APPIMAGE_PATH=""
CONFIG_DIR="${GREEN_TRACKER_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/gtclient}"
DATA_DIR="${GREEN_TRACKER_DATA_DIR:-$HOME/green_tracker_data}"
PURGE=0
PURGE_DATA=0
ASSUME_YES=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --install-dir) INSTALL_DIRS+=("$2"); shift 2 ;;
        --appimage)    APPIMAGE_PATH="$2"; shift 2 ;;
        --config-dir)  CONFIG_DIR="$2"; shift 2 ;;
        --data-dir)    DATA_DIR="$2"; shift 2 ;;
        --purge)       PURGE=1; shift ;;
        --purge-data)  PURGE_DATA=1; shift ;;
        -y|--yes)      ASSUME_YES=1; shift ;;
        --dry-run)     DRY_RUN=1; shift ;;
        -h|--help)     sed -n '2,9p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 2 ;;
    esac
done

if [[ ${#INSTALL_DIRS[@]} -eq 0 ]]; then
    if [[ -f "$SCRIPT_DIR/GTClient" ]]; then
        INSTALL_DIRS+=("$SCRIPT_DIR")
    fi
    INSTALL_DIRS+=("$HOME/.local/share/GTClient")
fi

log() { printf '\033[1;33m==>\033[0m %s\n' "$*"; }

rm_if() {
    local target="$1"
    if [[ -e "$target" || -L "$target" ]]; then
        if [[ "$DRY_RUN" == "1" ]]; then
            log "[DryRun] 将删除: $target"
        else
            rm -rf "$target"
            log "已删除: $target"
        fi
    fi
}

if [[ "$DRY_RUN" == "0" && "$ASSUME_YES" == "0" && -t 0 ]]; then
    printf "确认卸载 GTClient 应用及相关快捷方式/缓存？[y/N] "
    read -r answer
    case "$answer" in
        y|Y|yes|YES) ;;
        *) echo "已取消卸载。"; exit 0 ;;
    esac
    if [[ "$PURGE" == "0" ]]; then
        printf "是否同时删除用户配置目录（%s）？[y/N] " "$CONFIG_DIR"
        read -r purge_answer
        case "$purge_answer" in
            y|Y|yes|YES) PURGE=1 ;;
        esac
    fi
fi

# 快捷方式与启动器
rm_if "$HOME/.local/bin/gtclient"
rm_if "$HOME/.local/bin/GTClient"
rm_if "$HOME/.local/share/applications/GTClient.desktop"
rm_if "$HOME/.local/share/applications/gtclient.desktop"
rm_if "$HOME/Desktop/GTClient.desktop"
rm_if "$HOME/Desktop/gtclient.desktop"
rm_if "$HOME/.local/share/icons/hicolor/256x256/apps/gtclient.png"

if [[ -n "$APPIMAGE_PATH" ]]; then
    rm_if "$APPIMAGE_PATH"
fi

# 自动更新临时目录
TMP_ROOT="${TMPDIR:-/tmp}"
TMP_ROOT="${TMP_ROOT%/}"
shopt -s nullglob
for tmp_item in "$TMP_ROOT"/gtclient-update-*; do
    rm_if "$tmp_item"
done
shopt -u nullglob

# 安装目录
for dir in "${INSTALL_DIRS[@]}"; do
    rm_if "$dir"
done

if [[ "$PURGE" == "1" ]]; then
    rm_if "$CONFIG_DIR"
else
    log "已保留配置: $CONFIG_DIR（如需清除请加 --purge）"
fi

if [[ "$PURGE_DATA" == "1" ]]; then
    rm_if "$DATA_DIR"
else
    log "已保留采集数据: $DATA_DIR（如需清除请加 --purge-data）"
fi

echo "卸载完成。"
