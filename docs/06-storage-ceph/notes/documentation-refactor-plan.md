# 06-storage-ceph 文档重构规划（Phase 2 产出）

> **日期**：2026-12-09 ｜ **范围**：仅 `docs/06-storage-ceph/`（可读 00 章与其他章作全局上下文）
> **原则**：notes 原始记录全部保留；正式教程进 `guides/`；动态数字引用 current-state；不编造未验证数据

---

## 1. 当前目录问题（Phase 1 审计结论）

| # | 问题 | 证据 |
|---|---|---|
| 1 | 无 `guides/` 目录，正式教程散落在章根（10/20/30–36 共 9 篇），与 notes 混层 | `ls` 实测 |
| 2 | `10-storage-basics.md` 被 12/14/15 章以 `../06-storage-ceph/10-storage-basics.md` 引用（4 处），移动需同步改链 | grep 实测 |
| 3 | `20-ceph-csi-image-pull-failure.md` 是独立事故记录，未与 CSI 教程建立索引关系 | 内容核对 |
| 4 | `notes/ceph-audit/` 3 篇 md 与 `assets/ceph-audit/` 内容完全重复（25 txt 亦重复） | diff -rq 实测 |
| 5 | `10-storage-basics.md` 内嵌历史快照数字（88 GiB 等），已被 19 章审计标记为"易被当当前值" | g8 finding |
| 6 | 三篇历史快照（csi-restart-analysis / disk-optimization / cnpg-upgrade-postmortem）标注 Calico/1.22 时期，与现状冲突需隔离标注 | 文档头部自证 |
| 7 | 无 labs/ 目录；scripts/ 9 个脚本无统一索引 | `ls` 实测 |
| 8 | 30–36 七篇（本次会话产出）已按"概念/原理/现状/规范/实践/索引"成文，但位于章根且编号与 10/20 不衔接 | 本次产出 |

## 2. 原始资料分类（22 篇 notes 审计表）

| 原始文件 | 核心主题 | 子主题 | 类型 | 环境证据 | 重要结论 | 归入 guide |
|---|---|---|---|---|---|---|
| ceph-capacity-nearfull-audit-20261124 | Ceph 容量告警 | pool 拆解、etcd-backups 增长 | 审计 | ✅ 实测 | 容量排查范式 | 30 |
| ceph-storage-pressure-postmortem-20261124 | 存储压力复盘 | 告警链路、删除对象空间不降坑 | 事故复盘 | ✅ 实测 | PG 回收延迟认知 | 30 |
| ceph-disk-optimization-2026-11-05 | 磁盘占用两轮清理 | 镜像 GC/Harbor/PVE discard | 执行报告 | ✅ 实测（历史快照） | 清理顺序方法论 | 30 |
| sc-pv-pvc-relationship-2026-12-09 | SC/PV/PVC 字段 | 动态供给、claimRef | 教程 | ✅ 实测 | 两 SC 均动态供给 | 31 |
| ceph-rbd-released-pv-audit-20261005 | Released PV 审计 | 孤儿卷、僵尸镜像、泄漏链 | 审计 | ✅ 实测 | 两级泄漏、五项前置检查 | 31 |
| pv-cleanup-report | PV 清理执行 | 五步法、finalizer 卡住 | 执行报告 | ✅ 实测 | 成对删除纪律 | 31 |
| ceph-csi-operator-how-it-works-2026-11-09 | CSI Operator 原理 | CRD/reconcile/RBAC/leader election | 教程 | ✅ 实测 | Operator 通用模型 | 32 |
| ceph-csi-upgrade-to-operator-2026-11-09 | CSI 分阶段升级 | 3.16.2→3.18.2、GitOps | 执行报告 | ✅ 实测 | 升级纪律 | 32 |
| ceph-csi-restart-analysis | nodeplugin 重启 | 累计重启根因 | 事故复盘 | ✅ 实测（历史快照） | 排障路径 | 32 |
| cnpg-operator-how-it-works-2026-11-09 | CNPG 原理 | 三层结构/Instance Manager/Plugin | 教程 | ✅ 实测 | 为何不是 StatefulSet | 33 |
| cnpg-cluster-secrets-webhooks-2026-12-08 | Cluster/Secret/webhook | 11 Secret 分组、两类 webhook | 教程 | ✅ 实测 | secret↔角色对应 | 33 |
| pg-connection-auth-guide-2026-12-09 | 连接认证 | 三路径、pg_hba、遗留 secret | 教程 | ✅ 实测 | 超管无密码、socket 途径 | 33 |
| cnpg-barman-cloud-backup-system | 备份体系 | 三 CR 两流、覆盖面、PITR | 体系文档 | ✅ 实测 | 整实例备份 | 34 |
| ceph-rbd-released-pg-backup-implementation-20261005 | 备份建设过程 | RGW 用户、恢复演练 5 次排障 | 执行报告 | ✅ 实测 | 静默失败教训 | 34 |
| pg-daily-inspection-cookbook-2026-12-09 | 巡检 cookbook | 五对象 SQL、节奏 | 教程 | ✅ 实测 | failed_count 告警 | 35 |
| pg-roles-passwords-management-2026-12-09 | 角色与密码 | 8 角色、轮换三步 | 教程 | ✅ 实测 | NOSUPERUSER 模型 | 35 |
| compassio-pg-redis-ops-plan | compassio 运维方案 | 主库切换、RTO/RPO | 方案 | ✅ 巡检（只读） | 提升方案索引 | 35 |
| pg-s3-incident-report | 双事故复盘 | pg16-ceph-2 重启、tempo3 S3 失败 | 事故复盘 | ✅ 实测 | 根因链 | 35 |
| cnpg-upgrade-postmortem-2026-11-08 | CNPG 升级复盘 | 1.22→1.30.1、rp_filter | 事故复盘 | ✅ 实测（历史快照） | 升级踩坑 | 33/35 |
| minio-vs-ceph-rgw-analysis | 对象存储命名排查 | RGW 识别、两种访问路径 | 排查 | ✅ 实测 | 无 MinIO，是 RGW | 36 |
| ceph-s3-rbd-client-setup-20261006 | 节点客户端 | s3cmd/ceph-common 双通道 | 执行报告 | ✅ 实测 | 运维直连路径 | 36 |
| keycloak-gitlab-ceph-saml-sso | Dashboard SSO | SAML 桥、协议转换 | 实战记录 | ✅ 实测 | Keycloak 桥方案 | 36 |
| notes/ceph-audit/（3 md + 25 txt） | Ceph 主机审计 | 硬件/进程/服务 | 审计 | ✅ 实测 | 与 assets/ceph-audit 重复 | 30（索引） |

**成熟教程（章根，非 notes）**：`10-storage-basics.md`（存储基础大教程）、`20-ceph-csi-image-pull-failure.md`（CSI 镜像拉取事故）——应归入 guides 作为基础篇与案例篇。

## 3. 主题聚类结果（按知识依赖，非文件名）

```text
存储基础（磁盘/文件系统/CSI 概念）
   └─ 30 Ceph 集群运维（容量/健康/磁盘）        ← 底座
        └─ 31 存储卷生命周期（SC/PV/PVC/Released）
             └─ 32 CSI 与 Operator（驱动层）
                  └─ 33 CNPG 架构与连接（数据库平台）
                       ├─ 34 备份体系（数据安全）
                       └─ 35 日常运维（巡检/角色/密码）
36 对象存储与 SSO（横向：RGW + SAML 桥）
```

## 4. 建议的 guides/ 结构

| guide 文件 | 来源整合 | 处理方式 |
|---|---|---|
| `guides/01-storage-basics.md` | guides/01-storage-basics.md | **git mv** + 修复 12/14/15 章 4 处引用；内嵌历史数字改链 current-state |
| `guides/02-ceph-cluster-ops.md` | guides/02-ceph-cluster-ops.md | mv（内容已成文，本次会话产出） |
| `guides/03-storage-pv-lifecycle.md` | guides/03-… | mv |
| `guides/04-ceph-csi-operator.md` | guides/04-… | mv + 纳入 20 事故篇为 §6 案例 |
| `guides/05-cnpg-architecture.md` | guides/05-… | mv |
| `guides/06-pg-backup-system.md` | guides/06-… | mv |
| `guides/07-pg-daily-ops.md` | guides/07-… | mv |
| `guides/08-object-storage-sso.md` | guides/08-… | mv |
| `guides/09-ceph-csi-image-pull-failure.md` | guides/09-… | mv（独立案例篇，02/04 索引引用） |

编号语义：01 基础 → 02–08 主线依赖链 → 09 案例。章根只留 README + notes/ + assets/ + scripts/ + guides/。

## 5. notes ↔ guides 对应关系（每篇 guide 的 References 段落地表）

见 §2 表"归入 guide"列——22 篇 notes 全部有归属，无遗漏、无整篇复制（guide 只提炼结论+关键证据，原篇链接保留）。

## 6. 当前环境已验证证据（本次会话实测，2026-12-09）

| 证据 | 值 | 用于 |
|---|---|---|
| PV/PVC | 33/33 全 Bound | 31 |
| SC | ceph-rbd-sc（Retain/Immediate/扩容）、nfs-sc（Delete） | 31/32 |
| CNPG | healthy、-4 主/-3 备、async、slot 活跃 | 33/35 |
| 超管 | 无密码（rolpassword NULL）、socket 可连 | 33 |
| 备份 | ScheduledBackup 64d、451MB/3541 对象、failed 1 | 34 |
| 扩展 | pg_stat_statements 等 4 个可用未加载；pooler 未配；VolumeSnapshotClass 未装 | 33/34/35 |
| Ceph 阈值规范 | 0.85/0.90/0.95（OSDMap）、70–72% 水位线 | 02（联网核实） |
| m01 磁盘/内存 | 92% / available 1.8Gi | 02 |
| ceph-01 SSH | 密钥失效，Ceph 实时受限（标注未验证项） | 02 |

## 7. 知识冲突记录（不擅自裁决）

| 冲突 | 双方 | 处置 |
|---|---|---|
| CNI 时代 | csi-restart-analysis / disk-optimization（Calico 时期）vs current-state（Cilium 1.20.4） | guide 引用时保留"历史快照"标注 |
| CNPG 版本 | upgrade-postmortem（1.22 时期）vs 实测 1.30.1 | 同上 |
| 容量数字 | 10-storage-basics 内嵌 88 GiB 快照 vs current-state（权威） | guide 化时改引用，不删原文 |
| ceph-audit 双份 | notes/ceph-audit vs assets/ceph-audit 完全重复 | 保留双份（原始记录原则），README 注明互为副本 |

## 8. 待补充证据（后续 Phase 3 执行时如可访问则补）

- ceph-01 SSH 恢复后的 `ceph -s` / `ceph osd dump` 实时值（当前以 2026-11-24 审计为最新，标注 B 级证据）
- `20-ceph-csi-image-pull-failure.md` 事故时间点与当前 CSI 版本的关系核对
- labs/ 不存在：scripts/ 9 个脚本（orphan-cleanup、pitr-verify、rbd-du 等）承担实验角色，guide References 段索引即可，不新建 labs

## 9. 执行顺序（已完成 2026-12-09，结果见 documentation-refactor-report.md）

Phase 3：guides/ 建目录 → git mv 9 篇 → 修 12/14/15 引用 → 20 事故篇并入 04 §6 或独立 09（推荐独立，证据完整）→ 各 guide 补 References/scripts 索引
Phase 4：README 重定位为入口（知识地图/学习路线/索引），去除与 guides 重复的正文
Phase 5：链接/结构/内容/证据四检（python 链接检查 + git diff --check + 数字引用核对）
Phase 6：本报告落盘 `notes/documentation-refactor-report.md`
