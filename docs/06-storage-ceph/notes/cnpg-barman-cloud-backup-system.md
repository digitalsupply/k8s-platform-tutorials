# CNPG 备份体系：barman-cloud 插件、ObjectStore/ScheduledBackup/Backup CR、备份量与覆盖面

> 实测：2026-12-09，`pg16-ceph`（CNPG 1.30.1 + barman-cloud 插件 0.15.1），S3 对象为 s3cmd 实测。
> `Cluster` CR 本体（菜谱/厨师/菜、为什么不是 StatefulSet）见
> [cnpg-cluster-secrets-webhooks-2026-12-08.md](cnpg-cluster-secrets-webhooks-2026-12-08.md)；
> 本文讲**备份这一侧**：配置 CR、运行时注入、数据流、量、覆盖面、恢复。

---

## 一、barman-cloud 是什么

Barman 是 PostgreSQL 圈老牌备份工具（物理备份 + WAL 归档 + PITR），CloudNativePG
把它云化成 **barman-cloud**（`barman-cloud-backup` / `barman-cloud-wal-archive`）。
CNPG 1.30 起做成**插件架构**：operator 不再内置备份逻辑，而是把 barman-cloud 作为
sidecar 注入实例 Pod。旧方式（`barmanObjectStore` 内嵌在 Cluster spec）在 1.30 被
弃用——线上 `Backup` CR 的 method 列可以看到这条迁移线：

```text
pg16-ceph-before-plugin-20261108   barmanObjectStore   ← 升级前旧方式
pg16-ceph-check-20261109           plugin             ← 迁移后验证
pg16-ceph-daily-full-*             plugin             ← 现在每天跑的
```

## 二、三个配置 CR（platform/cnpg/cluster/）

```text
platform/cnpg/cluster/
├── cluster.yaml                    ← kind: Cluster（菜谱本体，含 plugins 声明）
├── objectstore.yaml                kind: ObjectStore     ← 备份目的地
├── scheduledbackup.yaml             kind: ScheduledBackup ← 定时计划
└── sealedsecret-pg-backup-s3-creds ← S3 凭据（SealedSecret）
```

### 1. ObjectStore——"存哪、怎么存、保留多久"

线上实测 `pg16-ceph-store`：

```yaml
spec:
  destinationPath: s3://pg-backups/        ← RGW 桶
  endpointURL: http://10.0.0.31:7480       ← Ceph RGW
  s3Credentials: {name: pg-backup-s3-creds} ← SealedSecret 解密
  configuration:
    data: {compression: gzip, jobs: 2}      ← 基础备份：gzip、2 并发
    wal: {compression: gzip, maxParallel: 2}← WAL：gzip、2 并发
  retentionPolicy: 30d                      ← 保留 30 天
```

### 2. ScheduledBackup——"什么时候跑"

线上实测 `pg16-ceph-daily-full`：

```yaml
spec:
  cluster: {name: pg16-ceph}
  schedule: 0 0 2 * * *     ← 每天 02:00
  method: plugin            ← 走插件
  pluginConfiguration: {name: barman-cloud.cloudnative-pg.io}
status:
  lastScheduleTime: 2026-12-08T02:00:00Z   ← 今天凌晨刚跑过
  nextScheduleTime: 2026-12-09T02:00:00Z
```

### 3. Backup——"每次执行的结果"

```text
kubectl get backups -n cnpg-system
pg16-ceph-daily-full-20261208020000   completed   ← 今天 02:00
pg16-ceph-daily-full-20261207020000   completed
...
```

`ScheduledBackup` 是计划（cron），`Backup` 是每次执行产生的记录 CR——
**计划与实例分离，改计划不影响历史记录**。

## 三、运行时：sidecar 注入（operator 日志实测）

operator 给**每个实例 Pod** 注入一个 initContainer（日志里的 JSON patch）：

```json
{"logger":"plugin-barman-cloud-lifecycle","content":"[
  {"op":"add","path":"/spec/volumes/4","value":{"name":"plugins","emptyDir":{}}},
  {"op":"add","path":"/spec/initContainers/1","value":{
     "name":"plugin-barman-cloud",
     "image":"ghcr.io/cloudnative-pg/plugin-barman-cloud-sidecar:v0.15.1",
     "args":["instance"],
     "volumeMounts":[...,{"name":"plugins","mountPath":"/plugins"}]}}]}"
```

线上实例 Pod 实测：

```text
kubectl get pod pg16-ceph-4 -o jsonpath='{.spec.initContainers[*].name}'
→ bootstrap-controller plugin-barman-cloud      ← 两个 initContainer
```

Cluster spec 里的声明：

```yaml
plugins:
  - name: barman-cloud.cloudnative-pg.io
    enabled: true
    isWALArchiver: true            # 关键：插件兼任 WAL 归档器
    parameters:
      barmanObjectName: pg16-ceph-store   # 指向 ObjectStore
      serverName: pg16-ceph
```

插件版本（sidecar 镜像 v0.15.1）独立于 operator 版本 pin——升级 operator
不动备份逻辑，升级备份逻辑不动 operator。

## 四、两条数据流（S3 实测）

### 流 1：WAL 归档（持续，秒级延迟）

```text
postgres archive_command（每个 WAL 段生成即触发，archive_timeout=5min）
  → 实例管理器 → sidecar（barman-cloud-wal-archive）→ gzip → S3
s3://pg-backups/pg16-ceph/wals/   ← 实测 3,477 个对象
```

WAL 是 PITR（任意时间点恢复）的原料。

### 流 2：基础备份（每天 02:00）

```text
ScheduledBackup（cron）→ operator 创建 Backup CR
  → 实例管理器经 sidecar 跑 barman-cloud-backup（gzip、2 并发）
  → S3 base/
s3://pg-backups/pg16-ceph/base/20261208T020001/   ← 今天的（目录名=备份时刻）
```

`backup.target: prefer-standby`——备份尽量在 standby 上跑，不打扰 primary。

### 流 3（升级/迁移时手工）：一次性 Backup CR

`pg16-ceph-pre-upgrade-20261108`、`pg16-ceph-before-plugin-20261108` 这类
是升级窗口手工触发的（`immediate: true`），留档用。

## 五、备份量与留存（s3cmd 实测 2026-12-09）

| 部分 | 大小 | 对象数 | 说明 |
|---|---|---|---|
| base/（基础备份） | **314 MB** | 64 个（32 份 × 2 对象） | 每天 02:00 全量，30 天留存 |
| wals/（WAL 归档） | **159 MB** | 3,477 个 | 持续归档，平均 46 KB/段 |
| **合计** | **≈ 451 MB** | **3,541 个** | 占 RGW 容量（81 GiB 已用）**不到 0.5%** |

每份 base 2 个对象：

```text
base/20261208T020001/
├── backup.info      1.4 KB   ← barman 元数据（backup_label、起始 LSN）
└── data.tar.gz     10.8 MB   ← 全库物理备份（gzip）
```

- 32 份目录从 `20261108` 到 `20261208`——正好 30 天留存 + 升级前后各一次；
- `retentionPolicy: 30d` 由 barman 自动执行（最旧 base 停在 30 天前），**无手动清理**；
- WAL 只保留覆盖现存 base 所需段（3,477 而非 30×288≈8,640）——保留策略自动裁剪。

## 六、覆盖面：备的是整台实例，不是单个库

barman-cloud 是**物理全量备份**（pg_basebackup 整个数据目录），一次覆盖实例里
**所有数据库**。实测 `pg16-ceph` 里的库：

```text
n8n        21 MB      ← 最大
keycloak   13 MB
compassio  8799 kB    ← 连接串实测：DATABASE_URL=...@pg16-ceph-rw.cnpg-system.svc:5432/compassio
mytest     7735 kB
deeptutor  7727 kB
```

compassio / keycloak / deeptutor / n8n 都是**同一物理集群的不同 database**
（不是不同实例）——compassio 的 DSN 就指向 `pg16-ceph-rw`。所以每天 02:00 的
10MB 备份 = 全部库全量。

集群其他数据存储的边界（实测）：

| 存储 | 备份状态 | 说明 |
|---|---|---|
| PostgreSQL（CNPG） | ✅ barman 全量 + WAL | 本文 |
| etcd（k8s API 状态） | ✅ 独立管道 | `etcd-backup/etcd-snapshot` CronJob，每小时快照 |
| Redis（compassio/deeptutor/argocd） | ⚠️ 不备 | 缓存/会话，可重建 |
| Harbor DB | ❌ 不在范围 | 外部 VM（192.168.67.202），Harbor 自己的策略 |
| PV 数据本身 | ⏸ 未配周期快照 | production-readiness 审计 P0 项之一 |

## 七、恢复（PITR 闭环）

```text
恢复某时刻 T：
  1. 选 T 之前最近的 base（base/20261207T020002/）
  2. 下载解压到新实例数据目录
  3. 重放 wals/ 里 T 之前的全部 WAL 段（按时间序）
  4. 到达 T，数据库就绪
```

演练脚本见 [recover-test.sh](../scripts/recover-test.sh)（当时验证 S3 备份可用性用的：
下载 base → gzip/tar 校验 → 关键 PG 文件齐全性 → WAL 归档可用性）。

## 八、新旧架构对比（为什么 1.30 改插件）

| | 旧（barmanObjectStore，≤1.29） | 新（plugin，1.30+） |
|---|---|---|
| 配置位置 | `Cluster.spec.backup.barmanObjectStore` 内嵌 | 独立 `ObjectStore` CR + `plugins` 声明 |
| 实现 | operator 内置 barman 逻辑 | operator 注入 sidecar，逻辑在 sidecar 镜像 |
| 版本管理 | 备份逻辑跟 operator | 插件版本独立 pin（sidecar 镜像） |
| 多集群复用 | 每集群一份内嵌配置 | ObjectStore 可被多 Cluster 引用 |

升级时踩的坑（弃用字段被 1.30 webhook 拦、`retentionPolicy` 从 Cluster spec 挪到
ObjectStore CR）见 [cnpg-upgrade-postmortem-2026-11-08.md](cnpg-upgrade-postmortem-2026-11-08.md)。

## 一句话

**barman-cloud = CNPG 的备份引擎：ObjectStore 声明"存到 S3 哪个桶、怎么压缩、留多久"，
ScheduledBackup 声明"每天 02:00 跑"，operator 把 sidecar 注入每个实例 Pod——WAL 实时归档
（3,477 个）、每天全量（30 天留存），合计 451MB / 3,541 对象，占 RGW 不到 0.5%；
备的是整台实例（n8n/keycloak/compassio/deeptutor 全在内），恢复 = 最近 base + WAL 重放。**
