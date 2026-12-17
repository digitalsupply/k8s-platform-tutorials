#!/usr/bin/env bash
# 双 Master 停机演练脚本（W5-1，2026-12-16 实录参数化）
# 风险控制：存活 master（m01）全程在线；只停 kubelet/etcd，不碰 worker
# 用法：bash w5-drill.sh [第一轮只停kubelet|第二轮停etcd|恢复]
set -euo pipefail

SURVIVOR=m01                    # 存活 master（演练全程在线）
TARGETS=(10.0.0.121 10.0.0.120) # 被停的 master（master01/master02）
VIP=10.0.0.168:6443
SSH="sshpass -p rootroot. ssh -o StrictHostKeyChecking=no -o ConnectTimeout=8"

phase="${1:-help}"

# 安全前置：确认存活 master 在线（否则演练不可恢复）
if ! $SSH root@$(getent hosts $SURVIVOR | awk '{print $1}') true 2>/dev/null; then
  echo "ABORT: 存活 master $SURVIVOR 不可达——演练不可恢复，终止"; exit 1
fi

case "$phase" in
  kubelet)   # 第一轮：停 kubelet（验证"停 kubelet ≠ 停集群"）
    for ip in "${TARGETS[@]}"; do
      echo "== 停 $ip kubelet =="
      $SSH root@$ip 'systemctl stop kubelet'
    done
    echo "观察：kubectl get nodes（应正常——静态 Pod 孤儿运行）"
    echo "      kubectl run（应成功——quorum 没丢）"
    ;;
  etcd)      # 第二轮：停 etcd 容器（真 quorum 丢失）
    for ip in "${TARGETS[@]}"; do
      C=$($SSH root@$ip 'crictl ps --name etcd | tail -1 | awk "{print \$1}"')
      echo "== 停 $ip etcd ($C) =="
      $SSH root@$ip "crictl stop $C"
    done
    echo "观察：kubectl get/run（应全 Timeout——quorum 丢失读+写全断）"
    echo "      curl -sk https://$VIP/healthz（VIP 应可达，healthz 报 etcd failed）"
    ;;
  recover)   # 恢复：kubelet start → 静态 Pod 重建 → quorum 回
    for ip in "${TARGETS[@]}"; do
      echo "== 恢复 $ip kubelet =="
      $SSH root@$ip 'systemctl start kubelet'
    done
    echo "等待 ~3 分钟（kubelet 接管静态 Pod + condition 翻转）"
    echo "验证：kubectl get nodes 全 Ready + etcd endpoint status"
    ;;
  *) echo "用法: $0 [kubelet|etcd|recover]"; exit 1 ;;
esac
