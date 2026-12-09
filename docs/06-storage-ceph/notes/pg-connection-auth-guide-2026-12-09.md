# PG 连接与认证指南（pg16-ceph 实测）

> **日期**：2026-12-09
> **集群**：`cnpg-system/pg16-ceph`（CloudNativePG，Operator 1.30.1，PG 16.15）
> **业务库**：`compassio`、`n8n`、`keycloak`、`deeptutor`
> **证据**：[pg-ops-evidence-20261209.txt](../assets/pg-ops/pg-ops-evidence-20261209.txt)
> **前置**：[cnpg-cluster-secrets-webhooks-2026-12-08.md](cnpg-cluster-secrets-webhooks-2026-12-08.md)（Secret 分组全景）

## 0. 结论先行

这个集群 `enableSuperuserAccess: false`，**超管 `postgres` 没有密码**。三种连接途径实测结果：

| 途径 | 命令要点 | 实测 |
|---|---|---|
| 应用用户（TCP） | `-h 127.0.0.1 -U <app用户> -d <库>` + secret 密码 | ✅ `n8nuser`、`compassio` 均成功 |
| 超管（unix socket） | exec 进 pod，去掉 `-h`，`-U postgres` | ✅ peer 认证不查密码 |
| 超管（TCP） | `-h 127.0.0.1 -U postgres` + 任何密码 | ❌ `password authentication failed` |

## 1. Secret 与角色的真实对应（实测矩阵）

Secret 里**有密码值**不代表这个值就是角色当前密码。本集群实测：

| Secret | username 字段 | 实际角色 | TCP 实测 |
|---|---|---|---|
| `cnpg-system/pg-secret` | `n8nuser` | n8n 业务角色（initdb owner） | ✅ 成功 |
| `compassio/compassio-db-credentials` | `compassio` | compassio 应用角色 | ✅ 成功 |
| `cnpg-system/pg-superuser-secret` | `postgres` | **不匹配**——`postgres` 角色 `rolpassword` 为 NULL | ❌ FATAL |

`pg_authid` 实测：

```text
n8nuser     | f        | 有密码（SCRAM verifier，133 字符）
postgres    | t（NULL） | 无密码
```

`pg-superuser-secret` 是 249 天前留下的遗留物：集群后来按 `enableSuperuserAccess: false`
重建/调整过，超管密码从未同步进这个 secret。**照它连超管必失败**（就是这条命令的报错）：

```bash
SUPASS=$(kubectl -n cnpg-system get secret pg-superuser-secret \
  -o jsonpath='{.data.password}' | base64 -d)
kubectl -n cnpg-system exec -it "$POD" -c postgres -- \
  env PGPASSWORD="$SUPASS" psql -h 127.0.0.1 -U postgres
# FATAL: password authentication failed for user "postgres"
```

## 2. pg_hba.conf 逐行解读（实测 dump）

CNPG 由 Operator 管理 `pg_hba.conf`，实测内容：

```text
local   all cnpg_metrics_exporter        peer   map=cnpg_metrics_exporter
local   all all                          peer   map=local
hostssl postgres streaming_replica        all    cert   map=cnpg_streaming_replica
hostssl replication streaming_replica     all    cert   map=cnpg_streaming_replica
hostssl all cnpg_pooler_pgbouncer         all    cert   map=cnpg_pooler_pgbouncer
host    all all                           all    scram-sha-256
```

- **前两行 local**：unix socket 一律 peer 认证——OS 用户匹配即放行，不查密码。这就是
  exec 进 pod 直连超管能工作的原因（exec 以 postgres OS 用户运行）。
- **中间三行 hostssl**：复制流和 PgBouncer 走证书（cert），未启用 PgBouncer 时第三行无流量。
- **最后一行 host**：所有 TCP 连接一律 scram-sha-256（`show password_encryption` 实测同值），
  必须真密码；超管没密码，所以 TCP 超管这条路是封死的。

## 3. 日常连接命令（可复制）

**应用用户（TCP，推荐）**

```bash
POD=$(kubectl -n cnpg-system get cluster pg16-ceph \
  -o jsonpath='{.status.currentPrimary}')
PW=$(kubectl -n cnpg-system get secret pg-secret \
  -o jsonpath='{.data.password}' | base64 -d)

kubectl -n cnpg-system exec -it "$POD" -c postgres -- \
  env PGPASSWORD="$PW" psql -h 127.0.0.1 -U n8nuser -d n8n
```

**超管（socket，集群内管理任务）**

```bash
POD=$(kubectl -n cnpg-system get cluster pg16-ceph \
  -o jsonpath='{.status.currentPrimary}')
kubectl -n cnpg-system exec -it "$POD" -c postgres -- \
  psql -U postgres
```

**业务 Pod 内连库（应用常态）**——不走 pod exec，直接用 Service 名：

```text
pg16-ceph-rw.cnpg-system.svc:5432   # 读写，主库
pg16-ceph-ro.cnpg-system.svc:5432   # 只读，备库（注意复制延迟）
```

实测端点：`pg16-ceph-rw` → 10.244.4.26（主 `pg16-ceph-4`）；`pg16-ceph-ro` → 10.244.3.127（备 `pg16-ceph-3`）。

## 4. 真需要 TCP 超管密码时

把 Cluster 的 `spec.enableSuperuserAccess` 改为 `true`，Operator 会生成标准
`pg16-ceph-superuser` secret（真超管密码）并同步到角色。这是集群配置变更，日常用 §3 的
socket 途径一般够了。

## 5. 遗留 secret 处置建议

`pg-superuser-secret` 建议删除（`kubectl -n cnpg-system delete secret pg-superuser-secret`），
避免后来者照旧文档踩坑。删除前确认没有应用真在用它（本集群实测：没有——它连不上 postgres，
也没有业务角色对得上）。compassio 仓库的运维手册已同步修正，见其仓库
`docs/30-PostgreSQL运维手册.md` §1.3。
