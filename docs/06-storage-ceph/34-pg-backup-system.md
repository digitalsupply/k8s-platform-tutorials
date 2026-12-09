# 34 · PostgreSQL 备份体系：barman-cloud、WAL 与 PITR

> **主题**：数据库备份恢复体系设计（DevOps 数据安全核心知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇**：[cnpg-barman-cloud-backup-system.md](notes/cnpg-barman-cloud-backup-system.md)、[ceph-rbd-released-pg-backup-implementation-20261005.md](notes/ceph-rbd-released-pg-backup-implementation-20261005.md)

---

## 1. 教训链：为什么要有这套体系

```
2026-10-05 审计发现：pg16-ceph 零备份
  ├─ spec.backup = null，WAL 归档是空操作（"Backup not configured, skip"）
  ├─ pg_stat_archiver archived_count=702 是虚高计数（命令正常退出但什么都没做）
  ├─ CNPG 条件 ContinuousArchiving=True 是假健康
  └─ 风险：主备同时损坏 = 数据永久丢失（当时唯一的额外副本是 2 个孤儿 PV）
        ↓
2026-10-05 当月：建设 barman-cloud 备份体系
        ↓
2026-12-09 巡检：ScheduledBackup 在跑，但 failed_count=1（2026-11-20 一次归档失败，待查）
```

**核心认知**：**"备份命令退出码 0" ≠ "备份成功"**——静默失败是备份体系最危险的故障模式，必须用独立手段验证（对象数、大小、恢复演练）。

## 2. 体系架构（三个 CR + 两条流）

```
Cluster.spec.backup.barmanObjectStore（存哪：S3/RGW 端点、bucket、保留期、凭据）
ScheduledBackup（何时：每天全量，Cron 表达式）
Backup CR（结果：每次执行的状态记录）
        ↓
sidecar 注入（operator 自动往实例 pod 注入 backup sidecar）
        ↓
流 1：WAL 归档（持续，秒级延迟，PITR 的基础）
流 2：基础备份（每天全量，barman-cloud-backup）
```

**覆盖面是整实例**——所有库、角色、配置、表空间都备，不是单库备份。这是 CNPG 备份与"应用级 dump"的本质区别。

## 3. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| 插件 | barman-cloud **0.15.1**（与 Operator 1.30.1 配套） |
| 目标 | S3（RGW，`pg-backups` bucket，独立 RGW 用户 + 配额） |
| ScheduledBackup | `pg16-ceph-daily-full`（64d），上次备份 10h 前 |
| 备份量实测（2026-12-09） | 451MB / 3541 对象（s3cmd 实测） |
| WAL 归档 | archived 2732 / **failed 1**（2026-11-20，一次失败待查） |

## 4. 推荐规范：备份策略设计

**3-2-1 原则落地到本集群**：
- **3 份副本**：主库 + 备库（复制）+ S3 备份（barman）——已达成
- **2 种介质**：RBD 块存储 + RGW 对象存储——已达成
- **1 份异地**：异地副本未达成（小集群，可接受；至少保证 S3 bucket 独立于存储故障域）

**保留策略**（ScheduledBackup spec）：

```yaml
# 每天全量 + WAL 持续归档；保留期按合规要求定
apiVersion: postgresql.cnpg.io/v1
kind: ScheduledBackup
metadata:
  name: pg16-ceph-daily-full
spec:
  cluster:
    name: pg16-ceph
  schedule: "0 2 * * *"
  retentionPolicy:
    retention: 7d          # 全量保留 7 天（示例值，按业务定）
```

**认证最小权限**（本集群实测设计）：
- 独立 RGW 用户（不是 admin），bucket policy 只授对象读写
- 用户配额防备份无限膨胀
- K8s Secret `pg-backup-s3-creds` 单独管理，与应用凭据隔离

## 5. PITR 恢复闭环（可执行）

```bash
# 1. 列可用备份（时间点）
kubectl -n cnpg-system get backup -o wide

# 2. 恢复演练：临时实例恢复（不影响生产）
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
# 3. 验证：行数/关键表比对
# 4. 清理演练对象
```

**恢复演练必须定期做**——没验证过的备份等于没有备份（2026-10-05 建设时做了 5 次排障才成功的恢复演练）。

## 6. 运维检查（可执行）

```bash
# 归档健康（failed_count 增长即告警）
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  psql -U postgres -At -c "select archived_count, failed_count, last_archived_time, last_failed_time from pg_stat_archiver"

# 失败原因排查（PG16 该视图不存失败原因文本 → sidecar 日志）
kubectl -n cnpg-system logs pg16-ceph-4 -c backup --tail=200 | grep -i fail

# 备份对象核对（独立验证：对象数 + 大小，不只信 CR 状态）
s3cmd ls s3://pg-backups/pg16-ceph/ | tail -20
```

**插件版本对齐**：barman-cloud 插件随 Operator 升级（1.30.1 ↔ 0.15.1），升级 Operator 时核对插件版本——版本错配是备份静默失败的常见原因。

## 7. 延伸

- CNPG 架构与连接 → [33-cnpg-architecture.md](33-cnpg-architecture.md)
- 巡检 cookbook → [35-pg-daily-ops.md](35-pg-daily-ops.md)
- 建设过程完整记录（含 5 次排障）→ notes/ceph-rbd-released-pg-backup-implementation-20261005.md
