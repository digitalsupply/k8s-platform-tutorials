#!/usr/bin/env bash
#
# rsync-backup.sh — rsync 增量备份封装
#
# 用途：封装 rsync 增量异步复制，带 dry-run 预览、限速、排除、日志留底。
# 用法：
#   ./rsync-backup.sh -s /data -d user@host:/backup/data [-l 50M] [-n] [-x '*.log']
#
# 选项：
#   -s SOURCE      源目录
#   -d DEST        目标目录（本地或 user@host:path）
#   -l BWLIMIT     限速，如 50M（默认不限）
#   -n DRYRUN      只演练不实际传输（dry-run）
#   -x EXCLUDE     排除规则，可多次（如 -x '*.log' -x '.tmp'）
#   -L LOGFILE     日志文件（默认 /var/log/rsync-backup.log）
#
# 说明：生产操作前建议先 -n 预览，确认 --delete 影响范围后再实跑。

set -euo pipefail

SOURCE=""
DEST=""
BWLIMIT=""
DRYRUN=0
EXCLUDES=()
LOGFILE="/var/log/rsync-backup.log"

usage() {
    sed -n '2,20p' "$0"
    exit 1
}

while getopts "s:d:l:n:x:L:h" opt; do
    case "$opt" in
        s) SOURCE="$OPTARG" ;;
        d) DEST="$OPTARG" ;;
        l) BWLIMIT="$OPTARG" ;;
        n) DRYRUN=1 ;;
        x) EXCLUDES+=("--exclude=$OPTARG") ;;
        L) LOGFILE="$OPTARG" ;;
        h) usage ;;
        *) usage ;;
    esac
done

if [[ -z "$SOURCE" || -z "$DEST" ]]; then
    echo "错误：必须指定 -s 源目录和 -d 目标目录" >&2
    usage
fi

if [[ ! -d "$SOURCE" ]]; then
    echo "错误：源目录不存在: $SOURCE" >&2
    exit 1
fi

# 组装 rsync 参数
RSYNC_ARGS=(-avz --delete --progress)

if [[ -n "$BWLIMIT" ]]; then
    RSYNC_ARGS+=(--bwlimit="$BWLIMIT")
fi

for ex in "${EXCLUDES[@]}"; do
    RSYNC_ARGS+=("$ex")
done

if [[ "$DRYRUN" -eq 1 ]]; then
    RSYNC_ARGS+=(--dry-run)
    echo "[dry-run] 预览模式，不会实际传输。目标: $DEST"
else
    echo "[run] 实际执行同步。目标: $DEST"
fi

echo "命令: rsync ${RSYNC_ARGS[*]} $SOURCE/ $DEST/" | tee -a "$LOGFILE"

rsync "${RSYNC_ARGS[@]}" "$SOURCE/" "$DEST/" 2>&1 | tee -a "$LOGFILE"

echo "[$(date '+%Y-%m-%d %H:%M:%S')] 完成，退出码 ${PIPESTATUS[0]}" | tee -a "$LOGFILE"
