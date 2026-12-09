# PG 角色、数据库与密码管理（pg16-ceph 实测）

> **日期**：2026-12-09
> **入口**：[pg-connection-auth-guide-2026-12-09.md](pg-connection-auth-guide-2026-12-09.md)
> **证据**：[pg-ops-evidence-20261209.txt](../assets/pg-ops/pg-ops-evidence-20261209.txt)

## 0. 本集群的角色模型（实测）

```sql
select rolname, rolsuper, rolcreaterole, rolcreatedb, rolcanlogin
from pg_roles where rolcanlogin order by 1;
```

实测 8 个可登录角色：

```text
cnpg_metrics_exporter | f | f | f | t   # Operator 监控 exporter
compassio            | f | f | f | t   # compassio 应用角色
deeptutor             | f | f | f | t   # deeptutor 应用角色
keycloak              | f | f | f | t   # keycloak 应用角色
n8nuser               | f | f | f | t   # n8n 应用角色（initdb owner）
postgres              | t | t | t | t   # 超管（无密码，仅 socket）
streaming_replica     | f | f | f | t   # 复制角色（cert 认证）
```

**模式**：应用角色一律 `NOSUPERUSER NOCREATEROLE NOCREATEDB`——应用连不上别人的库、
建不了角色，爆炸半径被限制在一个库内。超管只在建角色/建库、恢复、排障时用。

## 1. 建角色与建库（socket 途径实测命令模板）

`enableSuperuserAccess: false` 下超管无密码，走 unix socket（peer 认证）：

```bash
POD=$(kubectl -n cnpg-system get cluster pg16-ceph \
  -o jsonpath='{.status.currentPrimary}')

kubectl -n cnpg-system exec "$POD" -c postgres -- \
  psql -U postgres -v ON_ERROR_STOP=1 \
  -c "CREATE ROLE <app> LOGIN PASSWORD '<new-password>' NOSUPERUSER NOCREATEDB NOCREATEROLE;"

kubectl -n cnpg-system exec "$POD" -c postgres -- \
  psql -U postgres -v ON_ERROR_STOP=1 \
  -c "CREATE DATABASE <db> OWNER <app> ENCODING 'UTF8' LC_COLLATE 'C' LC_CTYPE 'C' TEMPLATE template0;"
```

密码用 `openssl rand -hex 24` 生成，只写进应用自己的 secret，不进命令历史与 Git。
本集群 compassio 实例就是这么建的（复盘见 compassio 仓库
`docs/28-复用cnpg-system-PostgreSQL迁移实录.md`）。

## 2. 密码轮换三步

以 compassio 角色为例（流程与坑详见 compassio 仓库
`docs/29-compassio-PostgreSQL连接与密码轮换.md`）：

```bash
# 1. 改角色密码（socket，无需旧密码）
kubectl -n cnpg-system exec -i "$POD" -c postgres -- \
  psql -U postgres -c "ALTER ROLE compassio WITH PASSWORD '<new>';"

# 2. 更新应用 secret（kubectl create secret 或 patch）
kubectl -n compassio create secret generic compassio-db-credentials \
  --from-literal=username=compassio --from-literal=password='<new>' \
  --dry-run=client -o yaml | kubectl apply -f -

# 3. 滚动重启应用（旧连接用旧密码，滚动期间双密码并存）
kubectl -n compassio rollout restart deploy/compassio-backend
```

要点：secret 与角色密码**必须同步**，只改一边必断连；滚动重启让长连接池换新密码；
轮换后跑 [巡检 cookbook](pg-daily-inspection-cookbook-2026-12-09.md) §1 确认新会话正常。

## 3. 弱密码风险提示（实测发现）

2026-12-09 实测：`pg-secret` 的 `n8nuser` 密码为 `app123` 这类弱口令。
共享集群里一个应用被拿下即可横向尝试其他库（虽然角色间权限隔离，密码喷洒仍可
枚举角色名）。建议纳入轮换计划换成 `rand -hex 24` 级强度。

## 4. secret 清理

`pg-superuser-secret`（遗留、与 postgres 不匹配）建议删除，理由见
[pg-connection-auth-guide-2026-12-09.md](pg-connection-auth-guide-2026-12-09.md) §5。
删除前 `kubectl -n cnpg-system get secret pg-superuser-secret -o jsonpath='{.metadata.creationTimestamp}'`
确认年龄，并全仓库 grep 一遍引用（compassio 仓库已清理）。
