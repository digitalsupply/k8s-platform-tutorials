# 33 · CNPG 架构与连接：Cluster、Secret、Webhook 与认证

> **主题**：CloudNativePG 工作原理 + 数据库连接认证（云原生数据层核心知识）
> **实测**：2026-12-09 现场核对（标注 ⁅实时⁆）
> **原篇**：[cnpg-operator-how-it-works-2026-11-09.md](notes/cnpg-operator-how-it-works-2026-11-09.md)、[cnpg-cluster-secrets-webhooks-2026-12-08.md](notes/cnpg-cluster-secrets-webhooks-2026-12-08.md)、[pg-connection-auth-guide-2026-12-09.md](notes/pg-connection-auth-guide-2026-12-09.md)

---

## 1. CNPG 的三层结构（菜谱 / 厨师 / 菜）

```
Cluster CRD（菜谱：期望状态）──> Operator（厨师：reconcile）──> 实例 Pod（菜：PG 进程）
```

- **Cluster**：`spec.instances`（副本数）、`spec.storageClass`（数据盘）、`spec.walStorage.storageClass`（WAL 盘）、`spec.backup`（备份配置）
- **为什么不是 StatefulSet**：CNPG 要管理的不只是 Pod——主备切换、证书轮换、备份、监控指标，每一项都超出 StatefulSet 的能力边界
- **Instance Manager**：pod 内 sidecar，operator 与 PG 实例之间的桥梁（复制 slot、备份触发、指标采集）

## 2. 本集群现状（⁅实时⁆ 2026-12-09）

| 项 | 值 |
|---|---|
| 集群 | `cnpg-system/pg16-ceph`，Operator **1.30.1**，PG **16.15** |
| 实例 | 2 个：`-4` 主（currentPrimary）/ `-3` 备，**async** 复制，复制 slot `_cnpg_pg16_ceph_3` 活跃 |
| 服务 | `pg16-ceph-rw`（读写→主）、`pg16-ceph-ro`（只读→备）、`pg16-ceph-r`（routing） |
| 业务库 | n8n / compassio / keycloak / deeptutor / mytest |
| 卷 | 数据盘 10Gi、WAL 盘 5Gi（扩容能力已开启） |
| Secret | 11 个（分组见 §3） |
| PgBouncer | **未配置**（`spec.pooler` 为空）→ 高并发场景见 §5 建议 |

## 3. 11 个 Secret 的分组逻辑

| 组 | 例子 | 谁生成 |
|---|---|---|
| 应用凭据 | `pg-secret`（n8nuser）、`compassio-db-credentials` | initdb/建角色时指定 |
| 复制 | `pg16-ceph-replication` | Operator 自动 |
| CA | `pg16-ceph-ca`、`cnpg-ca-secret` | Operator 自动 |
| 插件 | `plugin-barman-cloud-*` | Operator 自动 |
| Webhook | `cnpg-webhook-cert` | Operator 自动 |

**认证体系**（pg_hba.conf 由 Operator 管理，实测 dump）：

```text
local   all all        peer            # socket 不查密码
hostssl postgres streaming_replica all cert   # 复制走证书
hostssl replication streaming_replica all cert
hostssl all cnpg_pooler_pgbouncer all cert    # pooler 走证书
host    all all        all  scram-sha-256    # TCP 必须真密码
```

## 4. 连接三条路径（实测矩阵，可执行）

| 途径 | 命令 | 结果 |
|---|---|---|
| 应用用户 TCP | 见下方命令 | ✅ `n8nuser`/`compassio` |
| 超管 unix socket | `kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- psql -U postgres` | ✅ peer 认证不查密码 |
| 超管 TCP | `-h 127.0.0.1 -U postgres` + 任何密码 | ❌ 超管无密码 |

```bash
# 应用用户（TCP，密码从 secret 取）
PW=$(kubectl -n cnpg-system get secret pg-secret -o jsonpath='{.data.password}' | base64 -d)
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  env PGPASSWORD="$PW" psql -h 127.0.0.1 -U n8nuser -d n8n

# 业务 Pod 内连库（应用常态，走 Service，不走 pod exec）
# 读写：pg16-ceph-rw.cnpg-system.svc:5432
# 只读：pg16-ceph-ro.cnpg-system.svc:5432（注意复制延迟）
```

**最大的坑**：`pg-superuser-secret` 是遗留凭据——secret 里有值但**不是** postgres 当前密码（`pg_authid.rolpassword` 为 NULL，`enableSuperuserAccess: false`）。真凭据：`pg-secret`、`compassio-db-credentials`。

**推荐规范（enableSuperuserAccess 决策）**：
- `false`（本集群现状）：超管只能 socket——安全面最小，适合"备份体系 + 应用角色"已完备的集群
- `true`：生成 `pg16-ceph-superuser` secret，TCP 可连超管——需要外部工具直连超管（如 DBA 工具、监控 agent）时开启；开启后记得轮换一次密码并收敛 secret 访问

```bash
# 开启 TCP 超管（配置变更，operator 会生成标准 secret）
kubectl -n cnpg-system patch cluster pg16-ceph --type=merge \
  -p '{"spec":{"enableSuperuserAccess":true}}'
kubectl -n cnpg-system get secret pg16-ceph-superuser
```

## 5. 推荐规范：连接池与扩展

- **PgBouncer**：本集群未配。连接数增长（compassio 已 6 会话 + 池）后，`spec.pooler`（`pgbouncer` 类型 deployment）按官方模板启用——应用改连 pooler service，`-rw` 直连留给运维
- **`pg_stat_statements`**：实测**可用但未加载**——开启它需要共享_preload_libraries + 重启实例（`spec.postgresql.parameters.pg_stat_statements`），对性能监控价值大，低峰期执行
- **只读流量**：报表/分析走 `pg16-ceph-ro`，但注意备库复制延迟（实测 6ms，async 正常水位）

## 6. 两个 webhook 的区别（易混淆）

- **GitLab webhook**：CI 事件（push/merge）推给下游系统，属于 CI/CD 集成
- **CNPG admission webhook**：K8s API 准入控制（创建/更新 Cluster CRD 时校验），属于 K8s 扩展机制

两者都叫 webhook，机制完全不同——详见原篇 §4。

## 7. 延伸

- 备份体系 → [34-pg-backup-system.md](34-pg-backup-system.md)
- 日常巡检与角色管理 → [35-pg-daily-ops.md](35-pg-daily-ops.md)
- 升级复盘（1.22 → 1.30.1）→ notes/cnpg-upgrade-postmortem-2026-11-08.md
