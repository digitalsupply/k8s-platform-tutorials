# 06 · Storage / Ceph：RBD、PV 回收、备份与对象存储

> 本章解决的问题：Kubernetes 的存储底座（Ceph RBD + NFS）、卷生命周期（SC/PV/PVC/Released）、
> CSI 驱动与 Operator、CNPG 数据库平台、备份体系、对象存储与 SSO——全部基于本集群真实运维记录。
> **数字约定**：动态数字（PV 数、容量、版本）以 [current-state.md](../00-cluster-overview/assets/current-state.md) §6/§8 为准，本文不写死。

---

## 本章知识地图

```text
存储基础（磁盘/文件系统/PVE LVM-thin）        guides/01
   └─ Ceph 集群运维（容量/健康/磁盘）          guides/02
        └─ 存储卷生命周期（SC/PV/PVC/Released） guides/03
             └─ CSI 与 Operator（驱动层）       guides/04
                  └─ CNPG 架构与连接            guides/05
                       ├─ 备份体系（barman/PITR） guides/06
                       └─ 日常运维（巡检/角色）  guides/07
36 对象存储与 SSO（RGW + SAML 桥）             guides/08
案例：CSI 镜像拉取事故                          guides/09
灾备与 DR 演练                                guides/10
rsync 异步复制（增量同步/备份通道）            guides/11
```

## 学习路线

```text
01 存储基础 → 02 Ceph 集群 → 03 PV 生命周期 → 04 CSI/Operator → 05 CNPG
→ 06 备份 → 07 日常运维 → 08 对象存储/SSO → 09 案例复盘 → 10 灾备/DR → 11 rsync 异步复制
```

每篇 guide 统一结构：**概念 → 原理 → 关键配置 → 日常运维实践 → 本集群真实实践 → 故障排查 → 推荐规范 → 原篇索引**。

## guides 教程索引

| guide | 主题 | 覆盖的 notes |
|---|---|---|
| [01-storage-basics.md](guides/01-storage-basics.md) | 存储基础：分区/LVM/RAID/文件系统/fstab/NFS/Ceph/云盘/CSI/SMART 真机证据 | —（章根成熟教程迁入） |
| [02-ceph-cluster-ops.md](guides/02-ceph-cluster-ops.md) | Ceph 容量三级阈值、健康巡检、磁盘优化方法论 | capacity-nearfull-audit、storage-pressure-postmortem、disk-optimization |
| [03-storage-pv-lifecycle.md](guides/03-storage-pv-lifecycle.md) | SC/PV/PVC 关系、Released 状态机、清理五步法 | sc-pv-pvc-relationship、released-pv-audit、pv-cleanup-report |
| [04-ceph-csi-operator.md](guides/04-ceph-csi-operator.md) | CSI 双服务、Operator 通用模型、分阶段升级、排障 | csi-operator-how-it-works、csi-upgrade-to-operator、csi-restart-analysis |
| [05-cnpg-architecture.md](guides/05-cnpg-architecture.md) | CNPG 三层结构、Secret 分组、连接认证、webhook | operator-how-it-works、cluster-secrets-webhooks、pg-connection-auth-guide |
| [06-pg-backup-system.md](guides/06-pg-backup-system.md) | barman-cloud 三 CR 两流、PITR、零备份教训链 | cnpg-barman-cloud-backup-system、released-pg-backup-implementation |
| [07-pg-daily-ops.md](guides/07-pg-daily-ops.md) | 巡检五连 SQL、角色模型、密码轮换三步 | pg-daily-inspection-cookbook、pg-roles-passwords-management、compassio-pg-redis-ops-plan、pg-s3-incident-report、cnpg-upgrade-postmortem |
| [08-object-storage-sso.md](guides/08-object-storage-sso.md) | RGW vs MinIO、节点客户端、Dashboard SAML 桥 | minio-vs-ceph-rgw-analysis、ceph-s3-rbd-client-setup、keycloak-gitlab-ceph-saml-sso |
| [09-ceph-csi-image-pull-failure.md](guides/09-ceph-csi-image-pull-failure.md) | 案例：csi 镜像拉取失败致 PG Pod 卡 Init | —（章根事故篇迁入） |
| [10-velero-disaster-recovery.md](guides/10-velero-disaster-recovery.md) | Velero（概念，集群无）、灾备三层基线、DR 演练矩阵 | 灾备基线实测（etcd/CNPG/GitOps）；Velero 集群内无（如实） |
| [11-rsync-async-replication.md](guides/11-rsync-async-replication.md) | rsync 增量原理、异步复制用法、核心优势、rsyncd/Pod 迁移实践 | ceph-audit（rsync 守护进程）、prometheus-nfs-to-ceph、three-irreversibles |

## 真实集群实践概览

**存储层是集群外部的 Ceph**（Reef 18.2.8，3 mon）+ **PVE 本地 LVM-thin**（2026-12-09 实测：PVE 8.4.13，local-lvm 62.5%）：

| 项 | 值（2026-12-09 实测，详见 current-state） |
|---|---|
| StorageClass | `ceph-rbd-sc`（Retain/Immediate/可扩容）、`nfs-sc`（Delete） |
| PV / PVC | 33 / 33，全部 Bound |
| CNPG | `pg16-ceph` healthy，-4 主 / -3 备，async |
| 备份 | ScheduledBackup 64d，451MB/3541 对象，failed_count=1（2026-11-20 待查） |
| 超管 | 无密码（socket 途径），`pg-superuser-secret` 为遗留凭据勿用 |

## 重要故障案例索引（踩坑速查）

| 坑 | 一句话 | 详见 |
|---|---|---|
| 1 | `Retain` + StatefulSet 重建 = 孤儿 PV（两级泄漏） | [03](guides/03-storage-pv-lifecycle.md) §2 |
| 2 | 只删 PV 不删 RBD 镜像 → 永久泄漏 | [03](guides/03-storage-pv-lifecycle.md) §5 |
| 3 | `Released` PV 不是"还能恢复"，是垃圾或最后副本 | [03](guides/03-storage-pv-lifecycle.md) §5 |
| 4 | PG "归档成功"是假象（空操作也累计 archived_count） | [06](guides/06-pg-backup-system.md) §4 |
| 5 | `pg_xact/0000` 0 字节导致实例无限重启 | [07](guides/07-pg-daily-ops.md) §6 |
| 6 | Tempo 写 RGW 失败，先怀疑客户端是错的（是 RGW 不是 MinIO） | [08](guides/08-object-storage-sso.md) §1 |
| 7 | csi nodeplugin 重启 = kubelet/containerd 状态不一致 | [04](guides/04-ceph-csi-operator.md) §6 |
| 8 | NFS provisioner（example.com/nfs）已停止维护 | [03](guides/03-storage-pv-lifecycle.md) |
| 9 | `WATCH_NAMESPACE` 只 watch 一个命名空间 → 跨 ns 供给失效 | [04](guides/04-ceph-csi-operator.md) |
| 10 | Helm release 残留与 ArgoCD 争管 | [04](guides/04-ceph-csi-operator.md) |
| 11 | 标准 Ceph-CSI 镜像要求 x86-64-v3（CPU 不支持则 ImagePullBackOff） | [09](guides/09-ceph-csi-image-pull-failure.md) |
| 12 | 浮动镜像 tag 让"升级"不可复现 | [04](guides/04-ceph-csi-operator.md) §4 |
| 13 | `rp_filter=1` 让 CNPG webhook 全集群超时 | [05](guides/05-cnpg-architecture.md) |
| 14 | `Cluster`/Secret/webhook 概念混淆（菜谱 vs 凭据 vs 准入） | [05](guides/05-cnpg-architecture.md) §1 |
| 15 | rsyncd `use chroot=no` + 873 端口全开 = 备份通道裸奔 | [11](guides/11-rsync-async-replication.md) §5.2/§7 |

## 配套资产、脚本与原始资料

**资产**（`assets/`）：`ceph-audit/`（主机审计原始证据）、`storage-basics/`、`pg-ops/`（PG 认证/巡检实测证据）、`cnpg/`、`pv-list.yaml`、`etcd-backups-lifecycle.json` 等——索引见各 guide References 段。

**脚本**（`scripts/`，只读为主）：

| 脚本 | 用途 | 用于 guide |
|---|---|---|
| `ceph-orphan-cleanup.sh` | 孤儿 PV 识别与清理流程 | 03 |
| `find_orphan_pv.py` / `inspect-released-pv.sh` | Released PV 盘点/只读核验 | 03 |
| `rbd-du.sh` | RBD 实际占用批量 | 02 |
| `ceph_csi_inventory.py` | CSI 组件清单 | 04 |
| `pitr-verify.sh` / `recover-test.sh` | PITR/恢复演练 | 06 |
| `rsync-backup.sh` | rsync 增量备份封装（dry-run/限速/排除/日志） | 11 |
| `cleanup-etcd-backups.sh` / `enforce-rp-filter.sh` | 容量治理/rp_filter 修复 | 02/05 |

**原始资料**（`notes/` 全部保留，不得删除）：22 篇运维记录 + `ceph-audit/`（与 `assets/ceph-audit/` 互为副本）+ 重构规划 [documentation-refactor-plan.md](notes/documentation-refactor-plan.md)。每篇 guide 末尾的"原篇索引"给出逐篇对应。

**历史快照警示**：`ceph-csi-restart-analysis`、`ceph-disk-optimization-2026-11-05`、`cnpg-upgrade-postmortem` 三篇为 Calico/CNPG 1.22 时期记录，引用时注意与 current-state 区分。
