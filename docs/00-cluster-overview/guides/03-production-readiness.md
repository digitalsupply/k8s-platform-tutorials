# 03 · 生产化差距审计与滚动更新策略

> **主题**：K8s 生产化差距（P0/P1/P2 分级）+ Deployment 滚动更新参数审计
> **实测**：2026-11-09/17 历史实测（B 级）；滚动更新基线本次复核
> **原篇索引**：见 §5

---

## 1. 概念：什么是"生产化差距"

实验集群能跑 ≠ 生产可用。生产化差距 = **数据可恢复性、可用性、隔离性、可观测性**四个维度的缺失。本集群审计结论：**P0 6 项 / P1 17 项 / P2 8 项**——核心是"无 etcd 备份 + 无审计日志 + 无 Secret 加密 + 关键组件单副本"。

## 2. 原理：差距项的机制

| 差距 | 机制 | 后果 |
|---|---|---|
| 无 etcd 备份 | control plane 状态只有 etcd 一份 | etcd 双成员损坏 = 全集群状态丢失 |
| 无审计日志 | API Server `--authorization-log` 缺失 | 谁做了什么不可追溯（合规红线） |
| Secret 未静态加密 | etcd 明文存 Secret | 磁盘/备份泄露即凭据泄露 |
| kubelet 未预留 | `kube-reserved/system-reserved` 未配 | 系统进程与 Pod 抢资源，节点雪崩 |
| 69 个单副本 | Deployment/STS replicas=1 | 节点故障 = 服务中断，无 HA |
| PSA 未启用 | Pod Security Admission 缺 label | 特权容器随意起，隔离形同虚设 |

## 3. 本集群实践（审计基线 + 本次复核）

**滚动更新基线**（2026-11-17 审计 + 2026-12-09 复核）：53 个 Deployment 用默认 `RollingUpdate maxSurge=25%/maxUnavailable=25%`；11 个异常配置（maxUnavailable 绝对数 1 等四组）+ 12 个 Recreate——异常清单见原篇 §三。

**maxSurge/maxUnavailable 速查**：

| 配置 | 行为 | 适用 |
|---|---|---|
| surge 25%/unavail 25%（默认） | 先起新的再停旧的，最多超 1 副本 | 通用 |
| surge 0/unavail 0 | 原地替换，可用副本先降 | 严格保可用，慢 |
| surge ≥1/unavail 0 | 新 Ready 才停旧，全程不降 | 有状态/严格 SLA |

**minAvailable** = replicas − maxUnavailable（原生 API 无此字段，是语义概念）。

## 4. 推荐规范

- **P0 优先序**：etcd 备份 → API 审计日志 → Secret 加密（EncryptionConfiguration）→ kubelet 预留 → 关键组件 ≥2 副本
- **P1**：PDB 全覆盖（`PodDisruptionBudget`）+ HPA + PSA `restricted` + NetworkPolicy 覆盖 + ResourceQuota/LimitRange 全覆盖
- **滚动更新纪律**：有状态服务显式声明 surge/unavail；Recreate 仅限不能容忍双份的（如单写数据库直连）
- **审计节奏**：差距清单季度复审——已修复项移出，新增项按 P0→P2 排期

## 5. 本集群修复进展（B 级记录）

- ✅ etcd 备份：已补 `etcd-backup-daily` CronJob（assets 有 manifest）
- ✅ CNPG 备份体系：见 [06 章 guides/06](../../06-storage-ceph/guides/06-pg-backup-system.md)
- ⬜ API 审计日志 / Secret 静态加密：未做（生产化 P0 遗留）
- ⬜ PSA/NetworkPolicy 覆盖：见 02 章 Cilium guides 的 NetworkPolicy 实践

## 6. 原篇索引

| 原篇 | 整合内容 |
|---|---|
| [production-readiness-gaps-20261109.md](../notes/production-readiness-gaps-20261109.md) | P0/P1/P2 全景差距清单（691 行审计） |
| [rolling-update-strategy-audit-20261117.md](../notes/rolling-update-strategy-audit-20261117.md) | maxSurge/maxUnavailable/minAvailable 讲解 + 11 异常资源清单 |
| [cluster-diagnostics-20261007.md](../notes/cluster-diagnostics-20261007.md) | kube-proxy nftables 切换失败回滚记录（历史快照：Calico 时期） |
