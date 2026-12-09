# 10 · 备份恢复与灾备：Velero、Ceph 灾备与 DR 演练

> **主题**：K8s 资源级备份（Velero）、集群灾备体系、跨集群恢复、DR 演练方法论
> **实测**：Velero 集群内无（F 级）；灾备基线为历史实测（B 级：etcd 备份/CNPG 备份）
> **知识来源**：官方文档消化（D 级）

---

## 1. Velero（集群内无，F 级）

**概念**：K8s 资源+卷的备份恢复工具——按 namespace/label 选择性备份，etcd 级对象（PV 元数据/Deployment/Service…）进备份存储，卷数据走对象存储或快照。

**架构**：

```text
Velero server（集群内）→ 备份存储（文件系统/S3/RGW）
  Backup：资源清单（k8s API 导出）+ 卷数据（file store 或 CSI 快照）
  Restore：新集群 apply——资源重建 + 卷数据回灌
```

**CSI 集成**：Velero 走 CSI snapshot（VolumeSnapshotClass）——**本集群 VolumeSnapshotClass 未安装**（06 章 guides/03 §4）——Velero 的卷备份路径当前不可用，资源级备份可用但价值有限（资源可从 GitOps 重建）。

**重要性**：**条件性**——**有 GitOps 的集群，资源级备份的边际价值低**（Git 即备份）；Velero 的真正价值在**无 GitOps 的资源恢复 + 命名空间级迁移**。本集群 ArgoCD 覆盖持续提升（11 章 guides/01）——**暂不需要**，GitOps 是更强的"备份"。

## 2. 本集群灾备基线（现有能力盘点，B 级）

| 层 | 备份 | 恢复 | 状态 |
|---|---|---|---|
| etcd（control plane） | etcd-backup CronJob（00 章 guides/02 教训后补） | 快照恢复六步法 | ✅ 已落地 |
| PostgreSQL（CNPG） | barman-cloud + S3（06 章 guides/06） | PITR 演练 | ✅ 已落地（failed_count=1 待查） |
| 应用配置 | GitOps 仓库（ArgoCD） | git revert + sync | ✅ 已落地 |
| Ceph | 无独立备份（单副本池） | — | ⬜ 单副本池无备份能力 |
| 节点/PVE | PVE 快照（手动） | VM 级恢复 | ⚠️ 非体系化 |

**结论**：本集群灾备的核心资产 = **etcd 备份 + CNPG 备份 + GitOps**——三层已覆盖最关键的"状态可恢复"。

## 3. Ceph 灾备（集群内无独立方案，F 级）

**概念**：Ceph 灾备三档：
1. **多副本/EC pool**（数据冗余）——本集群全部 `size=3`（06 章 notes）——单 OSD 故障自愈
2. **geo 复制**（ Stretch/Standalone 异地）——需第二站点
3. **备份**（RBD 镜像导出/velero）——关键卷级

**重要性**：**条件性**——共生架构（00 章 guides/01）宿主机故障 = 双集群全灭——**PVE 层备份（VM 快照/异地）才是本环境的真灾备缺口**；Ceph 层 size=3 已覆盖组件级故障。

## 4. DR 演练方法论（重要性最高的"没有"）

**为什么演练**：备份不演练 = 没有备份——本集群两次验证（etcd 恢复实战 00 章 guides/02、CNPG PITR 演练 5 次排障 06 章 guides/06）。

**演练矩阵**（按恢复层级）：

| 层级 | 演练内容 | 频率 | 本集群 |
|---|---|---|---|
| etcd | 单成员恢复 + 快照恢复 | 半年 | ✅ 已实战 |
| CNPG | PITR 恢复演练 | 季度 | ✅ 已实战（建设期） |
| GitOps | 应用回滚演练（git revert + sync） | 季度 | ⬜ 未体系化 |
| PVE | VM 级恢复（快照→VM 重建） | 年度 | ⬜ 未体系化 |
| 全集群 | 跨集群恢复（新集群建起） | 年度 | ⬜ F 级（无第二集群） |

## 5. 推荐规范

- **演练优先于工具**：Velero 采购前先跑通现有三层演练（etcd/CNPG/GitOps）
- **PVE 层灾备补位**：共生架构的最大风险在宿主机——VM 快照/异地副本优先级高于 K8s 层工具
- **GitOps 是最强备份**：资源级灾备以 GitOps 覆盖率为准（11 章 guides/01）
- **演练留痕**：每次演练记录 RTO/RPO 实测值——SLO 的数据来源（17 章 guides/01）
