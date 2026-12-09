# 35 · PostgreSQL 日常运维：巡检、角色与密码

> **主题**：数据库日常运维操作手册（SRE cookbook）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇索引**：见 §6

---

## 1. 概念：角色模型与巡检对象

**角色模型**（最小权限原则的数据库落地）：

```
应用角色：NOSUPERUSER NOCREATEDB NOCREATEROLE + 只拥有自己的库
  → 爆炸半径限制在一个库内：连不上别人的库、建不了角色、改不了全局配置
超管角色：仅运维管理任务用（建角色/建库、恢复、排障）
复制角色：专用于流复制，cert 认证，不可登录业务
```

**巡检五对象**（每天/每周的固定检查面）：

| 对象 | 视图 | 看什么 |
|---|---|---|
| 会话 | `pg_stat_activity` | 谁在连、连接池识别、异常会话 |
| 复制 | `pg_stat_replication` | 主→备延迟、状态 |
| 归档 | `pg_stat_archiver` | WAL 归档健康（failed_count） |
| 锁 | `pg_locks` | 阻塞等待 |
| 大小 | `pg_database`/`pg_stat_user_tables` | 容量趋势、死元组 |

## 2. 原理：五个视图背后的机制

- **`pg_stat_activity`**：每个后端进程一行——`application_name` 由应用连接时设置（连接池常不设，故"为空的多是池"）；`state='idle'` 且 `xact_start` 非空的长事务是锁与性能问题的常见源头
- **`pg_stat_replication`**：备库连主库的 replication 连接——`write_lag`（主写完 WAL 到备收到）、`replay_lag`（备重放到）；**async 模式下 lag 是常态**（本集群 6ms 属正常水位），sync 模式才保证零丢失但牺牲写延迟
- **`pg_stat_archiver`**：WAL 归档器统计——`archived_count` 只增不减（历史累计），`failed_count` 是关键告警指标；**注意：命令正常退出但什么都没做（空操作）也会累计 archived_count**——这就是 2026-10-05 假健康的原理
- **`pg_locks`**：`granted=false` 表示在等锁——>0 即有阻塞链，查 `pg_blocking_pids()` 定位源头
- **复制 slot**（`_cnpg_<cluster>_<instance>`）：主库为每个备维护的"已发 WAL 水位"——slot 不活跃（备挂了）会积 WAL 撑爆磁盘，`active` 列是健康信号

## 3. 本集群现状（⁅实时⁆ 2026-12-09 实测基线）

```
角色：8 个可登录（cnpg_metrics_exporter/compassio/deeptutor/keycloak/n8nuser/streaming_replica
     + postgres 超管无密码），应用全部 NOSUPERUSER
会话：compassio 连接池 4 + 手工会话 2、keycloak JDBC 1、n8n 1、复制连接 1
复制：pg16-ceph-3 streaming/async，write_lag 1.8ms、replay_lag 6ms（正常水位）
归档：archived 2732 / failed 1（2026-11-20 一次失败待查）
锁：未获锁 0；长事务：仅巡检 SQL 自身
大小：n8n 21MB、keycloak 13MB、compassio 8.8MB、其余 ~7.7MB（都很轻）
```

## 4. 推荐规范

- **角色治理**：新应用一律独立角色 + 独立 secret；应用间不共享凭据；超管仅 socket 途径（[05-cnpg-architecture](../guides/05-cnpg-architecture.md) §4）
- **密码策略**：`openssl rand -hex 24` 级强度——本集群实测 `pg-secret` 存在 `app123` 级弱口令，**建议纳入轮换**
- **扩展启用**：`pg_stat_statements` 可用未加载——慢查询分析基础，低峰期开；`max_connections` 关注增长，超 60 启用 PgBouncer
- **死元组**：`pg_stat_user_tables.n_dead_tup` 趋势增长 → 评估 autovacuum 调参

## 5. 日常运维实践（可执行）

**巡检五连（每天跑 ①③⑤，每周跑 ②④）**

```bash
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- psql -U postgres -At <<'SQL'
-- ① 会话分布（连接池识别）
select datname, usename, coalesce(application_name,'<none>') app, count(*)
from pg_stat_activity group by 1,2,3 order by 4 desc;
-- ② 库/表大小
select datname, pg_size_pretty(pg_database_size(datname)) from pg_database
where datname not in ('template0','template1') order by 1;
-- ③ 复制延迟（超秒级要查：备 IO、网络、WAL 积压）
select application_name, state, sync_state, write_lag, replay_lag
from pg_stat_replication;
-- ④ WAL 归档（failed_count 增长即告警）
select archived_count, failed_count, last_archived_time, last_failed_time
from pg_stat_archiver;
-- ⑤ 锁与长事务
select count(*) from pg_locks where not granted;
select pid, usename, now()-xact_start dur, left(query,60)
from pg_stat_activity where state<>'idle' and xact_start is not null
order by 3 desc limit 10;
SQL
```

**建角色/建库模板**（socket 途径）

```bash
POD=$(kubectl -n cnpg-system get cluster pg16-ceph -o jsonpath='{.status.currentPrimary}')
kubectl -n cnpg-system exec "$POD" -c postgres -- \
  psql -U postgres -c "CREATE ROLE <app> LOGIN PASSWORD '$(openssl rand -hex 24)' NOSUPERUSER NOCREATEDB NOCREATEROLE;"
kubectl -n cnpg-system exec "$POD" -c postgres -- \
  psql -U postgres -c "CREATE DATABASE <db> OWNER <app> ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;"
```

**密码轮换三步**（secret 与角色密码必须同步，只改一边必断连）

```bash
kubectl -n cnpg-system exec -i "$POD" -c postgres -- \
  psql -U postgres -c "ALTER ROLE compassio WITH PASSWORD '<new>';"
kubectl -n compassio create secret generic compassio-db-credentials \
  --from-literal=username=compassio --from-literal=password='<new>' \
  --dry-run=client -o yaml | kubectl apply -f -
kubectl -n compassio rollout restart deploy/compassio-backend   # 滚动期间双密码并存
```

## 6. 原篇索引

| 原篇 | 内容 |
|---|---|
| [pg-daily-inspection-cookbook-2026-12-09.md](../notes/pg-daily-inspection-cookbook-2026-12-09.md) | 巡检 SQL 全部实测输出、WAL 归档失败排查（sidecar 日志法）、巡检节奏 |
| [pg-roles-passwords-management-2026-12-09.md](../notes/pg-roles-passwords-management-2026-12-09.md) | 8 角色实测属性、建角色/建库、轮换三步、弱密码风险提示 |
| [compassio-pg-redis-ops-plan.md](../notes/compassio-pg-redis-ops-plan.md) | compassio PG/Redis 运维提升方案（主库故障切换、RTO/RPO） |
| [pg-s3-incident-report.md](../notes/pg-s3-incident-report.md) | `pg16-ceph-2` 频繁重启 + tempo3 Block 落 S3 失败根因（历史） |
| [cnpg-upgrade-postmortem-2026-11-08.md](../notes/cnpg-upgrade-postmortem-2026-11-08.md) | CNPG 1.22 → 1.30.1 升级踩坑（历史快照） |
