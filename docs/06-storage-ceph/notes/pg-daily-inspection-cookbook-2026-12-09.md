# PG 日常巡检 Cookbook（pg16-ceph 实测）

> **日期**：2026-12-09
> **入口**：[pg-connection-auth-guide-2026-12-09.md](pg-connection-auth-guide-2026-12-09.md)（怎么连进来）
> **证据**：[pg-ops-evidence-20261209.txt](../assets/pg-ops/pg-ops-evidence-20261209.txt)
> **集群数字**（库数、会话数等）随集群变化，引用时以 [current-state.md](../../00-cluster-overview/assets/current-state.md) 为准

以下 SQL 全部在 2026-12-09 现场执行过，输出为实测值。巡检脚本统一走超管 socket：

```bash
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  psql -U postgres -At -c "<SQL>"
```

## 1. 会话与连接分布

```sql
select datname, usename, coalesce(application_name,'<none>') app, count(*)
from pg_stat_activity group by 1,2,3 order by 4 desc;
```

实测（截选）：

```text
compassio|compassio|<none>|4      # compassio-backend 连接池
compassio|compassio|psql|2         # 人的手工会话
n8n|n8nuser|<none>|1              # n8n 后端
keycloak|keycloak|PostgreSQL JDBC Driver|1
|streaming_replica|pg16-ceph-3|1   # 复制连接
```

要点：`application_name` 为空的多是连接池；看到陌生 `usename`/`app` 组合就要查来源。

## 2. 库与表大小

```sql
select datname, pg_size_pretty(pg_database_size(datname))
from pg_database where datname not in ('template0','template1') order by 1;
```

实测：n8n 21 MB、keycloak 13 MB、compassio 8.8 MB、deeptutor/mytest/postgres 各约 7.7 MB——
业务都很轻。大表定位：

```sql
select relname, pg_size_pretty(pg_total_relation_size(relid))
from pg_stat_user_tables order by 2 desc limit 10;
```

compassio 最大表 `users` 272 kB；n8n 最大 `project_relation` 96 kB。库小不代表可以跳过
`pg_total_relation_size`（索引+TOAST 全算），巡检时按此 SQL 扫一遍即可。

## 3. 复制延迟（主→备）

```sql
select application_name, state, sync_state,
       write_lag, replay_lag
from pg_stat_replication;
```

实测：`pg16-ceph-3|streaming|async|00:00:00.001816|00:00:00.006013`——
async 模式下 replay_lag 6 ms属正常水位。**超过秒级就要查**：备库 IO、网络、WAL 积压
（`pg_wal` 目录、`pg_stat_archiver` 的 failed_count 是否在涨）。

## 4. WAL 归档（barman-cloud 插件，S3）

```sql
select archived_count, failed_count,
       last_archived_time, last_failed_time
from pg_stat_archiver;
```

实测：`2732|1|2026-12-09 11:46:36|2026-11-20 07:57:29`——
**发现 1 次归档失败（2026-11-20）**。PG16 的 `pg_stat_archiver` 不存失败原因文本，
排查要翻 barman sidecar 日志：

```bash
kubectl -n cnpg-system logs pg16-ceph-4 -c backup --tail=200 \
  | grep -i fail
```

归档失败不处理会拖垮 PITR 能力（详见 [cnpg-barman-cloud-backup-system.md](cnpg-barman-cloud-backup-system.md)），
巡检时 `failed_count` 增长即告警。

## 5. 锁与长事务

```sql
-- 未获锁等待（>0 即有阻塞）
select count(*) from pg_locks where not granted;

-- 活跃事务时长（xact_start 非空且 state<>'idle'）
select pid, usename, now()-xact_start dur, left(query,60)
from pg_stat_activity
where state<>'idle' and xact_start is not null
order by 3 desc limit 10;
```

实测：`0` 个未获锁；最长活跃事务是巡检 SQL 自身。巡检习惯：这两条随 §1 一起跑，
`dur` 出现分钟级事务就追 `left(query,60)` 看是谁。

## 6. 建议节奏

| 频率 | 检查 |
|---|---|
| 每天 | §1 会话分布、§3 复制延迟、§5 锁/长事务 |
| 每周 | §2 库/表大小趋势、§4 WAL 归档 failed_count |
| 变更后 | 角色/库变更记录（[pg-roles-passwords-management-2026-12-09.md](pg-roles-passwords-management-2026-12-09.md)） |
