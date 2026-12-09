# 33 · CNPG 架构与连接：Cluster、Secret、Webhook 与认证

> **主题**：CloudNativePG 工作原理 + 数据库连接认证（云原生数据层核心知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇索引**：见 §7

---

## 1. 概念：三层结构与两类 webhook

```
Cluster CRD（菜谱：期望状态）──> Operator（厨师：reconcile）──> 实例 Pod（菜：PG 进程）
```

- **Cluster**：`spec.instances`（副本数）、`spec.storageClass`（数据盘）、`spec.walStorage.storageClass`（WAL 盘）、`spec.backup`（备份配置）
- **为什么不是 StatefulSet**：CNPG 要管理的不只是 Pod——主备切换、证书轮换、备份、监控指标，每一项都超出 StatefulSet 的能力边界
- **Instance Manager**：pod 内 sidecar，operator 与 PG 实例之间的桥梁（复制 slot、备份触发、指标采集）

**两类 webhook（易混淆）**：

| | GitLab webhook | CNPG admission webhook |
|---|---|---|
| 机制 | CI 事件（push/merge）HTTP POST 给下游 | K8s API 准入控制（创建/更新 CRD 时校验） |
| 归属 | CI/CD 集成 | K8s 扩展机制 |
| 触发 | 仓库事件 | API 请求到达 validating/mutating 阶段 |

## 2. 原理：Instance Manager、证书轮换与 pg_hba 管理

**Instance Manager 的职责**（pod 内 sidecar，与 postgres 容器并列）：
- 维护复制 slot（`_cnpg_<cluster>_<instance>`，实测 `_cnpg_pg16_ceph_3` 活跃）
- 触发备份/恢复（barman-cloud 调用入口）
- 采集指标给 Prometheus（`cnpg_metrics_exporter` 角色）
- 管理 `pg_hba.conf`/`postgresql.conf`（Operator 下发参数，IM 落盘）

**证书体系**：Operator 生成 CA（`pg16-ceph-ca`）→ 签发实例证书/复制证书/客户端证书，轮换由 Operator 自动执行——应用侧只需信任 CA。

**pg_hba.conf 实测 dump**（Operator 管理，应用不可手改）：

```text
local   all all        peer            # socket 不查密码（OS 用户匹配即放行）
hostssl postgres streaming_replica all cert   # 复制走证书
hostssl replication streaming_replica all cert
hostssl all cnpg_pooler_pgbouncer all cert    # pooler 走证书
host    all all        all  scram-sha-256    # TCP 必须真密码
```

## 3. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| 集群 | `cnpg-system/pg16-ceph`，Operator **1.30.1**，PG **16.15** |
| 实例 | 2 个：`-4` 主（currentPrimary）/ `-3` 备，**async** 复制，复制 slot 活跃 |
| 服务 | `pg16-ceph-rw`（读写→主）、`pg16-ceph-ro`（只读→备）、`pg16-ceph-r`（routing） |
| 业务库 | n8n / compassio / keycloak / deeptutor / mytest |
| 卷 | 数据盘 10Gi、WAL 盘 5Gi（扩容能力已开启） |
| Secret | 11 个（分组见 §4） |
| PgBouncer | **未配置**（`spec.pooler` 为空）→ 见 §5 建议 |

## 4. 11 个 Secret 的分组逻辑

| 组 | 例子 | 谁生成 |
|---|---|---|
| 应用凭据 | `pg-secret`（n8nuser）、`compassio-db-credentials` | initdb/建角色时指定 |
| 复制 | `pg16-ceph-replication` | Operator 自动 |
| CA | `pg16-ceph-ca`、`cnpg-ca-secret` | Operator 自动 |
| 插件 | `plugin-barman-cloud-*` | Operator 自动 |
| Webhook | `cnpg-webhook-cert` | Operator 自动 |

**连接三条路径（实测矩阵）**：

| 途径 | 命令要点 | 结果 |
|---|---|---|
| 应用用户 TCP | `-h 127.0.0.1 -U <app> -d <db>` + secret 密码 | ✅ `n8nuser`/`compassio` |
| 超管 unix socket | exec 进 pod 去掉 `-h`，`-U postgres` | ✅ peer 认证不查密码 |
| 超管 TCP | `-h 127.0.0.1 -U postgres` + 任何密码 | ❌ 超管无密码 |

```bash
# 应用用户（TCP，密码从 secret 取）
PW=$(kubectl -n cnpg-system get secret pg-secret -o jsonpath='{.data.password}' | base64 -d)
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  env PGPASSWORD="$PW" psql -h 127.0.0.1 -U n8nuser -d n8n
# 超管（socket）
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- psql -U postgres
# 业务 Pod 内连库（应用常态，走 Service）
# 读写：pg16-ceph-rw.cnpg-system.svc:5432 / 只读：pg16-ceph-ro...（注意复制延迟）
```

**最大的坑**：`pg-superuser-secret` 是遗留凭据——secret 里有值但**不是** postgres 当前密码（`pg_authid.rolpassword` 为 NULL，`enableSuperuserAccess: false`）。真凭据：`pg-secret`、`compassio-db-credentials`。

## 5. 推荐规范

**enableSuperuserAccess 决策**：
- `false`（本集群现状）：超管只能 socket——安全面最小，适合"备份体系 + 应用角色"已完备的集群
- `true`：生成 `pg16-ceph-superuser` secret，TCP 可连超管——需要外部工具直连超管时开启；开启后轮换一次密码并收敛 secret 访问

```bash
kubectl -n cnpg-system patch cluster pg16-ceph --type=merge \
  -p '{"spec":{"enableSuperuserAccess":true}}'
kubectl -n cnpg-system get secret pg16-ceph-superuser
```

**连接池**：compassio 连接池已 6 会话，增长后 `spec.pooler`（`pgbouncer` 类型 deployment）按官方模板启用——应用改连 pooler service，`-rw` 直连留给运维。

**扩展**：`pg_stat_statements` 实测**可用未加载**——慢查询分析基础，开启需 `spec.postgresql.parameters` 加 `shared_preload_libraries=pg_stat_statements` + 实例重启（低峰期）。

## 6. 延伸

- 备份体系 → [06-pg-backup-system](../guides/06-pg-backup-system.md)
- 日常巡检与角色管理 → [07-pg-daily-ops](../guides/07-pg-daily-ops.md)

## 7. 原篇索引

| 原篇 | 内容 |
|---|---|
| [cnpg-operator-how-it-works-2026-11-09.md](../notes/cnpg-operator-how-it-works-2026-11-09.md) | Operator、Instance Manager、Plugin、reconcile 全过程（1060 行深度篇） |
| [cnpg-cluster-secrets-webhooks-2026-12-08.md](../notes/cnpg-cluster-secrets-webhooks-2026-12-08.md) | `Cluster` CRD、11 个 Secret 分组、GitLab webhook vs admission webhook、证书与排障 |
| [pg-connection-auth-guide-2026-12-09.md](../notes/pg-connection-auth-guide-2026-12-09.md) | 连接三条路径实测矩阵、secret↔角色真实对应、pg_hba 逐行解读 |
