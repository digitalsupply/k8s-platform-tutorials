# 35 · PostgreSQL 日常运维：巡检、角色与密码

> **主题**：数据库日常运维操作手册（SRE cookbook）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇**：[pg-daily-inspection-cookbook-2026-12-09.md](notes/pg-daily-inspection-cookbook-2026-12-09.md)、[pg-roles-passwords-management-2026-12-09.md](notes/pg-roles-passwords-management-2026-12-09.md)、[compassio-pg-redis-ops-plan.md](notes/compassio-pg-redis-ops-plan.md)、[pg-s3-incident-report.md](notes/pg-s3-incident-report.md)

---

## 1. 角色模型（本集群实测，⁅实时⁆）

8 个可登录角色，应用一律 `NOSUPERUSER NOCREATEROLE NOCREATEDB`——**爆炸半径限制在一个库内**：应用连不上别人的库、建不了角色。超管 `postgres` 仅 socket 途径（见 [33-cnpg-architecture.md](33-cnpg-architecture.md)）。

```
cnpg_metrics_exporter / compassio / deeptutor / keycloak / n8nuser / streaming_replica
postgres（超管，无密码）
```

**推荐规范（角色治理）**：
- 新应用一律 `CREATE ROLE ... NOSUPERUSER NOCREATEDB NOCREATEROLE`，库内 owner 即可
- 应用之间不共享角色——每应用独立凭据，爆炸半径最小
- 密码策略：`openssl rand -hex 24` 级强度（本集群实测 `pg-secret` 存在 `app123` 级弱口令，**建议纳入轮换**）

**建角色/建库模板**（socket 途径，可执行）：

```bash
POD=$(kubectl -n cnpg-system get cluster pg16-ceph -o jsonpath='{.status.currentPrimary}')
kubectl -n cnpg-system exec "$POD" -c postgres -- \
  psql -U postgres -c "CREATE ROLE <app> LOGIN PASSWORD '$(openssl rand -hex 24)' NOSUPERUSER NOCREATEDB NOCREATEROLE;"
kubectl -n cnpg-system exec "$POD" -c postgres -- \
  psql -U postgres -c "CREATE DATABASE <db> OWNER <app> ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;"
```

## 2. 密码轮换三步（可执行）

```bash
# 1. 改角色密码（socket，无需旧密码）
kubectl -n cnpg-system exec -i "$POD" -c postgres -- \
  psql -U postgres -c "ALTER ROLE compassio WITH PASSWORD '<new>';"
# 2. 更新应用 secret
kubectl -n compassio create secret generic compassio-db-credentials \
  --from-literal=username=compassio --from-literal=password='<new>' \
  --dry-run=client -o yaml | kubectl apply -f -
# 3. 滚动重启（旧连接用旧密码，滚动期间双密码并存）
kubectl -n compassio rollout restart deploy/compassio-backend
```

secret 与角色密码**必须同步**，只改一边必断连。轮换后跑 §3 巡检确认新会话正常。

## 3. 巡检 cookbook（全部实测 SQL，可执行）

```bash
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- psql -U postgres -At <<'SQL'
-- ① 会话分布（连接池识别：application_name 为空的多是池）
select datname, usename, coalesce(application_name,'<none>') app, count(*)
from pg_stat_activity group by 1,2,3 order by 4 desc;
-- ② 库/表大小
select datname, pg_size_pretty(pg_database_size(datname)) from pg_database
where datname not in ('template0','template1') order by 1;
-- ③ 复制延迟（async 模式 replay_lag 6ms 属正常，超秒级要查）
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

**实测基线（2026-12-09）**：会话以 compassio 连接池为主、复制 replay_lag 6ms、未获锁 0、无业务长事务、库大小 7.7–21MB（都很轻）。

**节奏**：每天跑 ①③⑤；每周跑 ② + ④ 的 failed_count 趋势。

## 4. 推荐规范：扩展与容量预留

- **`pg_stat_statements`**：实测**可用未加载**——慢查询分析的基础，开启需 `spec.postgresql.parameters` 加 `shared_preload_libraries=pg_stat_statements` + 实例重启（低峰期）
- **`max_connections`**：默认 100，compassio 连接池增长后关注；超 60 建议启用 PgBouncer（见 [33-cnpg-architecture.md](33-cnpg-architecture.md) §5）
- **死元组**：`pg_stat_user_tables` 的 `n_dead_tup` 趋势增长 → 评估 autovacuum 调参（`spec.postgresql.parameters.autovacuum_vacuum_cost_delay`）

## 5. 事故复盘索引

- `pg16-ceph-2` 频繁重启 + tempo3 Block 落 S3 失败 → notes/pg-s3-incident-report.md
- CNPG 1.22 → 1.30.1 升级踩坑（rp_filter、barman 插件、switchover）→ notes/cnpg-upgrade-postmortem-2026-11-08.md（历史快照）
- compassio PG/Redis 运维提升方案（主库故障切换、RTO/RPO）→ notes/compassio-pg-redis-ops-plan.md
