#!/usr/bin/env bash
# etcd 磁盘写满诊断脚本（预案，未实写填满——执行填满需单独授权）
# 只读诊断：水位 + etcd 健康 + quota 对照
set -euo pipefail

ETCD_DATA="${ETCD_DATA:-/var/lib/etcd}"
ETCD_ENDPOINTS="${ETCD_ENDPOINTS:-http://127.0.0.1:2379}"

echo "== 磁盘水位 =="
df -h "$ETCD_DATA" | tail -1

echo "== etcd 健康 =="
ETCDCTL_API=3 etcdctl --endpoints="$ETCD_ENDPOINTS" endpoint status 2>&1 | head -3 || echo "（endpoint 失败——etcd 可能不可用）"

echo "== backend 大小 vs quota =="
curl -s --max-time 5 "http://127.0.0.1:9090/metrics" 2>/dev/null | grep -E 'etcd_mvcc_db_total_db_size|etcd_server_has_leader' | head -4 || echo "（metrics 不可用）"

echo "== 满了时的处置顺序（预案）=="
echo "1. etcdctl compact <revision>（历史清理）"
echo "2. 备份后停 etcd → 删旧 WAL（留最新 snapshot）→ 启动"
echo "3. 扩磁盘（PVE VM 磁盘 + growpart + resize）"
echo "注：本脚本只诊断不写——实写填满演练需单独授权"
