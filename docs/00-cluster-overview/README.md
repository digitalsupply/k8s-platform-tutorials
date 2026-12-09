# 00 · 集群全景：这套环境到底是什么样

> 本章回答：这套实验环境的真实拓扑、它离生产差多远、关键运维实战（etcd 恢复）。
> **数字约定**：动态数字以 [assets/current-state.md](assets/current-state.md) 为唯一来源（采集脚本 `python3 assets/collect_current_state.py`），本文不写死。

---

## 本章知识地图

```text
环境定位与拓扑（PVE 共生）        guides/01
   ├─ etcd 运维与恢复实战         guides/02
   ├─ 生产化差距审计               guides/03
   └─ 工具链版本对照               guides/04
```

## guides 教程索引

| guide | 主题 | 覆盖的 notes |
|---|---|---|
| [01-cluster-architecture.md](guides/01-cluster-architecture.md) | 拓扑真相：K8s 与 Ceph 共生于一台 PVE；三个地址；共生架构推论 | infra-topology-truth、k8s-cluster-report（历史快照） |
| [02-etcd-recovery.md](guides/02-etcd-recovery.md) | etcd quorum 原理、单成员数据目录误删六步恢复实战、备份规范 | etcd-member-datadir-recovery-20261117 |
| [03-production-readiness.md](guides/03-production-readiness.md) | 生产化差距 P0/P1/P2 分级、滚动更新 maxSurge/maxUnavailable 审计 | production-readiness-gaps-20261109、rolling-update-strategy-audit-20261117、cluster-diagnostics-20261007（历史快照） |
| [04-toolchain-versions.md](guides/04-toolchain-versions.md) | 工具链版本全景与升级路径 | 工具链版本对照表 |

## 真实集群概览（2026-12-09 实测）

| 项 | 值 |
|---|---|
| 环境定位 | 单机共生实验平台（PVE 8.4.13，42 vCPU / 61.5 GiB） |
| K8s | v1.35.9，6 节点（3 cp + 3 worker），Cilium 1.20.4 |
| Ceph | Reef 18.2.8，HEALTH_OK，42.3% RAW 占用 |
| 唯一数字源 | [current-state.md](assets/current-state.md)（重跑脚本更新） |

## 重要踩坑速查

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | PVE 断电被当成"K8s 组件随机崩溃"——共生架构一起停 | [01](guides/01-cluster-architecture.md) §2 |
| 2 | `kubectl top` 不是真实内存（缺 cgroup 指标时虚低） | 04 章 memory-analysis |
| 3 | 版本表只看"能跑"不看官方测试矩阵 | [04](guides/04-toolchain-versions.md) |
| 4 | 实验环境"全组件"不是生产架构 | [03](guides/03-production-readiness.md) |
| 5 | etcd 单成员目录误删可恢复，但无备份 = 全集群不可恢复 | [02](guides/02-etcd-recovery.md) §6 |

## 资产、脚本与原始资料

- **资产**：`assets/current-state.md`（唯一数字源）、`collect_current_state.py`（只读采集）、`current-state-raw-20261110.md`（历史 dump）、root-workspace-inventory、cnpg/ceph 证据目录
- **脚本**：`collect_current_state.py`（重采入口）
- **原始资料**：`notes/` 7 篇全部保留（拓扑真相、etcd 恢复 627 行、生产化审计 691 行、滚动更新审计、集群诊断、版本对照、k8s-cluster-report 历史快照）；全仓库重构报告见 [documentation-refactor-report.md](notes/documentation-refactor-report.md)
