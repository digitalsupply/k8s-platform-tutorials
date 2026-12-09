# 34 · PostgreSQL 备份体系：barman-cloud、WAL 与 PITR

> **主题**：数据库备份恢复体系设计（DevOps 数据安全核心知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇索引**：见 §6

---

## 1. 概念：备份体系的四组基本概念

| 概念 | 定义 | 本集群对应 |
|---|---|---|
| **RPO**（恢复点目标） | 最多丢多少数据 | WAL 持续归档 → 秒级 |
| **RTO**（恢复时间目标） | 多快恢复服务 | PITR 演练实测：分钟级 |
| **基础备份** | 某时刻的完整数据副本（barman-cloud-backup 做物理拷贝） | 每天 02:00 全量 |
| **WAL 归档** | 预写日志持续外送——基础备份之后到故障点之间的全部变更 | 秒级延迟持续归档 |

**物理备份 vs 逻辑备份**：物理（文件级拷贝，barman/pg_basebackup）快、能 PITR、版本耦合；逻辑（pg_dump）慢、跨版本、但粒度灵活。CNPG 体系走物理路线。

**PITR**（Point-in-Time Recovery）：基础备份 + 重放 WAL 到任意时间点——数据库备份的终极形态。

## 2. 原理：barman-cloud 插件体系（三个 CR + 两条流）

```
Cluster.spec.backup.barmanObjectStore（存哪：S3/RGW 端点、bucket、保留期、凭据）
ScheduledBackup（何时：Cron 表达式，触发全量）
Backup CR（结果：每次执行的状态记录）
        ↓
sidecar 注入：Operator 把 backup sidecar 塞进实例 pod（实测 pod 内容器含 backup）
        ↓
流 1：WAL 归档——实例写满 WAL 段 → sidecar 调 barman-cloud-wal-archive → S3（持续、秒级延迟）
流 2：基础备份——ScheduledBackup 到点 → sidecar 调 barman-cloud-backup → S3（每天全量）
```

**覆盖面是整实例**：所有库、角色、配置、表空间都备——这是 CNPG 备份与"应用级 dump"的本质区别（应用 dump 只覆盖应用自己知道的库，角色/配置/其他库会漏）。

**恢复原理**：从 S3 拉基础备份 → 起临时实例 → 重放 WAL 段到目标时间点 → 验证 → 切换。

## 3. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| 插件 | barman-cloud **0.15.1**（与 Operator 1.30.1 配套） |
| 目标 | S3（RGW，`pg-backups` bucket，独立 RGW 用户 + 配额） |
| ScheduledBackup | `pg16-ceph-daily-full`（64d），上次备份 10h 前 |
| 备份量实测 | 451MB / 3541 对象（s3cmd 实测） |
| WAL 归档 | archived 2732 / **failed 1**（2026-11-20，一次失败待查） |

## 4. 教训链：为什么要有这套体系

```
2026-10-05 审计发现：pg16-ceph 零备份
  ├─ spec.backup = null，WAL 归档是空操作（"Backup not configured, skip"）
  ├─ pg_stat_archiver archived_count=702 是虚高计数（命令正常退出但什么都没做）
  ├─ CNPG 条件 ContinuousArchiving=True 是假健康
  └─ 风险：主备同时损坏 = 数据永久丢失（当时唯一的额外副本是 2 个孤儿 PV）
        ↓
2026-10-05 当月：建设 barman-cloud 备份体系（含 5 次排障的恢复演练）
        ↓
2026-12-09 巡检：体系在跑，但发现 failed_count=1（待查）
```

**核心认知**：**"备份命令退出码 0" ≠ "备份成功"**——静默失败是备份体系最危险的故障模式，必须用独立手段验证（对象数、大小、恢复演练）。

## 5. 推荐规范

**3-2-1 原则落地**：3 份副本（主 + 备 + S3）✅ / 2 种介质（RBD + RGW）✅ / 1 份异地（未达成，小集群可接受，至少保证 bucket 独立于存储故障域）。

**保留策略**（ScheduledBackup spec，按合规定）：

```yaml
apiVersion: postgresql.cnpg.io/v1
kind: ScheduledBackup
metadata:
  name: pg16-ceph-daily-full
spec:
  cluster:
    name: pg16-ceph
  schedule: "0 2 * * *"
  retentionPolicy:
    retention: 7d        # 全量保留 7 天（示例值）
```

**认证最小权限**（本集群实测设计）：独立 RGW 用户（非 admin）→ bucket policy 只授对象读写 → 用户配额防膨胀 → K8s Secret `pg-backup-s3-creds` 与应用凭据隔离。

**插件版本对齐**：barman-cloud 插件随 Operator 升级（1.30.1 ↔ 0.15.1）——升级 Operator 时核对插件版本，版本错配是备份静默失败的常见原因。

## 6. 日常运维实践（可执行）

**巡检（每天）**

```bash
# 归档健康：failed_count 增长即告警
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  psql -U postgres -At -c "select archived_count, failed_count, last_archived_time, last_failed_time from pg_stat_archiver"
# 失败原因排查（PG16 该视图不存原因文本 → sidecar 日志）
kubectl -n cnpg-system logs pg16-ceph-4 -c backup --tail=200 | grep -i fail
# 独立验证：不只信 CR 状态，查对象数+大小
s3cmd ls s3://pg-backups/pg16-ceph/ | tail -20
```

**PITR 恢复演练（定期做，没验证过的备份等于没有备份）**

```bash
# 1. 列可用备份（时间点）
kubectl -n cnpg-system get backup -o wide
# 2. 临时实例恢复（不影响生产）
kubectl -n cnpg-system apply -f - <<'EOF'
apiVersion: postgresql.cnpg.io/v1
kind: Backup
metadata:
  name: drill-restore
spec:
  cluster:
    name: pg16-ceph
  method: barmanObjectStore
EOF
# 3. 验证：行数/关键表比对 → 4. 清理演练对象
```

## 7. 原篇索引

| 原篇 | 内容 |
|---|---|
| [cnpg-barman-cloud-backup-system.md](../notes/cnpg-barman-cloud-backup-system.md) | barman-cloud 插件体系、三个 CR、sidecar 注入实测、备份量与覆盖面、PITR 闭环 |
| [ceph-rbd-released-pg-backup-implementation-20261005.md](../notes/ceph-rbd-released-pg-backup-implementation-20261005.md) | 建设过程完整记录：RGW 用户创建、Secret 写入、WAL 归档生效、5 次排障的恢复演练 |
