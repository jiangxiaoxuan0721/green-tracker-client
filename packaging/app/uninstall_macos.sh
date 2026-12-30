#!/usr/bin/env bash
# 卸载绿意追踪客户端软件（GTClient）macOS 独立应用
#
#   ./uninstall_macos.sh                 卸载应用与缓存，保留配置与采集数据
#   ./uninstall_macos.sh --purge         同时删除用户配置目录
#   ./uninstall_macos.sh --purge-data    同时删除本地采集数据
#   ./uninstall_macos.sh --dry-run       仅预览将要删除的路径
#   ./uninstall_macos.sh -y              非交互模式直接执行
set -euo pipefail

APP_PATHS=()
CONFIG_DIR="${GREEN_TRACKER_CONFIG_DIR:-${XDG_CONFIG_HOME:-$HOME/.config}/gtclient}"
APP_SUPPORT_DIR="$HOME/Library/Application Support/GTClient"
DATA_DIR="${GREEN_TRACKER_DATA_DIR:-$HOME/green_tracker_data}"
PURGE=0
PURGE_DATA=0
ASSUME_YES=0
DRY_RUN=0

while [[ $# -gt 0 ]]; do
    case "$1" in
        --app)         APP_PATHS+=("$2"); shift 2 ;;
        --config-dir)  CONFIG_DIR="$2"; shift 2 ;;
        --data-dir)    DATA_DIR="$2"; shift 2 ;;
        --purge)       PURGE=1; shift ;;
        --purge-data)  PURGE_DATA=1; shift ;;
        -y|--yes)      ASSUME_YES=1; shift ;;
        --dry-run)     DRY_RUN=1; shift ;;
        -h|--help)     sed -n '2,8p' "$0" | sed 's/^# \{0,1\}//'; exit 0 ;;
        *) echo "未知参数: $1" >&2; exit 2 ;;
    esac
done

if [[ ${#APP_PATHS[@]} -eq 0 ]]; then
    APP_PATHS=(
        "/Applications/GTClient.app"
        "$HOME/Applications/GTClient.app"
    )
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
    printf "确认卸载 GTClient 应用及相关缓存？[y/N] "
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

if [[ "$DRY_RUN" == "0" && "$(uname -s)" == "Darwin" ]]; then
    pkill -x GTClient >/dev/null 2>&1 || true
fi

for app in "${APP_PATHS[@]}"; do
    rm_if "$app"
done

rm_if "$HOME/Library/Caches/GTClient"
rm_if "$HOME/Library/Caches/cn.greentracker.gtclient"
rm_if "$HOME/Library/Preferences/cn.greentracker.gtclient.plist"
rm_if "$HOME/Library/Saved Application State/cn.greentracker.gtclient.savedState"

TMP_ROOT="${TMPDIR:-/tmp}"
TMP_ROOT="${TMP_ROOT%/}"
shopt -s nullglob
for tmp_item in "$TMP_ROOT"/gtclient-update-*; do
    rm_if "$tmp_item"
done
shopt -u nullglob

if [[ "$PURGE" == "1" ]]; then
    rm_if "$CONFIG_DIR"
    rm_if "$APP_SUPPORT_DIR"
else
    log "已保留配置: $CONFIG_DIR（如需清除请加 --purge）"
    if [[ -e "$APP_SUPPORT_DIR" ]]; then
        log "已保留配置: $APP_SUPPORT_DIR（如需清除请加 --purge）"
    fi
fi

if [[ "$PURGE_DATA" == "1" ]]; then
    rm_if "$DATA_DIR"
else
    log "已保留采集数据: $DATA_DIR（如需清除请加 --purge-data）"
fi

echo "卸载完成。"
