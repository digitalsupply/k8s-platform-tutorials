# 08 · 控制面 HA：API Server、kube-vip 与 etcd

> 本章解决：apiserver 内存治理与 HA 架构、kube-vip VIP 架构与租约治理、etcd 数据与迁移。
> **数字约定**：动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准。

---

## 本章知识地图

```text
apiserver 内存与 HA        guides/01
   ├─ kube-vip VIP 治理    guides/02
   └─ etcd 数据与迁移      guides/03
```

## guides 教程索引

| guide | 主题 | 覆盖资料 |
|---|---|---|
| [01-apiserver-ha.md](guides/01-apiserver-ha.md) | apiserver 内存模型（watch 分布不均）、HA 架构问题（VIP 单点） | apiserver-memory-analysis、apiserver-remediation、kube-vip-apiserver-analysis |
| [02-kube-vip.md](guides/02-kube-vip.md) | leader election、"不续约"100% 误报分析、重启 50+ 根因、Plan A 全流程 | kubevip 系列四篇 |
| [03-etcd-data-migration.md](guides/03-etcd-data-migration.md) | etcd 数据边界、快照迁移机制 | k8s-etcd-data-and-migration（恢复实战见 00 章 guides/02） |

## 真实集群概览（2026-12-09）

| 项 | 值 |
|---|---|
| 控制面 | 3 节点（m01/master01/master02），kube-vip VIP `10.0.0.168:6443` |
| apiserver | watch 分布不均（治理中）；访问统一走 VIP |
| etcd | 3 成员，备份 CronJob 已补（00 章审计 P0 修复） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | kubelet 直连 apiserver IP = HA 单点，切换不生效 | [01](guides/01-apiserver-ha.md) §3 |
| 2 | 告警阈值 = 指标固有噪声下限 = 结构性误报（kube-vip 案例） | [02](guides/02-kube-vip.md) §2 |
| 3 | 整数 step 采样对齐周期 → "完全正常"错误结论 | [02](guides/02-kube-vip.md) §2 |
| 4 | 租约丢失 ≠ VIP 立刻断（ARP 停止广播但地址在） | [02](guides/02-kube-vip.md) §1 |
| 5 | 节点维护窗口（containerd/kubelet 重启）→ kube-vip 连锁重启 | [02](guides/02-kube-vip.md) §3 |

## 原始资料

`notes/` 8 篇 + `notes/apiserver-remediation-20261109/` 全保留；etcd 恢复实战（单成员目录误删）见 00 章 guides/02。
