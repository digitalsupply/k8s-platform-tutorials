# CNPG 的 Cluster、11 个 Secret 与 admission webhook：把三个容易混淆的概念讲清

> **日期**：2026-12-08
> **集群**：kubeadm Kubernetes `v1.35.9`，Cilium `1.20.4`（KPR + native routing）
> **CNPG**：Operator `1.30.1`，Barman Cloud Plugin `0.15.1`
> **PostgreSQL**：`pg16-ceph`，2 实例，当前 primary `pg16-ceph-4`
> **命名空间**：`cnpg-system`
> **证据**：`assets/cnpg/live/` 下的 Cluster 摘要、Secret 清单、Webhook 清单（均已去值）

本文回答三个经常被混在一起的问题：

1. `kubectl get cluster` 里的 `Cluster` 到底是什么？
2. `cnpg-system` 里这 11 个 Secret 分别干什么？
3. GitLab 也有 webhook，CNPG 为什么还要搞一套 webhook？

先给结论：

> **`Cluster` 是 CNPG 的自定义资源（CRD），不是 Kubernetes 集群，也不是 StatefulSet。**
>
> **11 个 Secret 分四组：Operator 自身、PostgreSQL TLS、业务/备份凭据、Barman 插件。**
>
> **两个 webhook 只是同名：GitLab webhook 是“事件回调”，CNPG webhook 是“Kubernetes 准入控制”。**

---

## 1. 现场基线

```bash
kubectl -n cnpg-system get cluster pg16-ceph
kubectl -n cnpg-system get pods -l cnpg.io/cluster=pg16-ceph -o wide
kubectl -n cnpg-system get secrets
kubectl get validatingwebhookconfiguration,mutatingwebhookconfiguration | grep -i cnpg
```

当前结果（摘要）：

| 项 | 当前值 |
|---|---|
| Cluster | `cnpg-system/pg16-ceph` |
| 状态 | `Cluster in healthy state` |
| 实例 | `2/2`，primary `pg16-ceph-4` |
| PostgreSQL 镜像 | `ghcr.io/cloudnative-pg/postgresql:16.15` |
| 写 Service | `pg16-ceph-rw` |
| 任意实例 Service | `pg16-ceph-r` |
| 只读 Service | `pg16-ceph-ro` |
| 备份 | Barman Cloud Plugin `0.15.1` + `ObjectStore/pg16-ceph-store` |
| Secret 数量 | 11 |
| Webhook | 5 个 Validating + 4 个 Mutating |

两个实例：

```text
pg16-ceph-3   2/2 Running   replica   worker01
pg16-ceph-4   2/2 Running   primary   worker02
```

> `2/2` 不是“两个 PostgreSQL 容器”，而是 `postgres` + `plugin-barman-cloud` 原生 sidecar。
> `bootstrap-controller` 是 init container，初始化完成后退出。

---

## 2. `Cluster` 资源是什么

### 2.1 一句话

`Cluster` 是 CNPG 提供的一个 **CRD**：

```text
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
```

它描述“我要一个什么样的 PostgreSQL 集群”，由 CNPG Operator 持续 reconcile 成
Pod、Service、PVC、Secret、PDB、Lease 等真实资源。

```bash
kubectl api-resources | grep clusters.postgresql.cnpg.io
```

实际：

```text
clusters   Cluster   postgresql.cnpg.io/v1   true   Cluster
```

所以：

```bash
kubectl get cluster -n cnpg-system
```

看到的是 **CNPG 的数据库集群对象**，不是 Kubernetes 节点集群。

### 2.2 三个容易混淆的“集群”

| 名字 | 实际是什么 | 怎么查 |
|---|---|---|
| Kubernetes 集群 | 由 kube-apiserver、etcd、节点组成 | `kubectl get nodes`、`kubectl cluster-info` |
| CNPG `Cluster` | 一个 PostgreSQL 集群的期望状态 | `kubectl -n cnpg-system get cluster` |
| StatefulSet | Kubernetes 的工作负载对象 | `kubectl -n cnpg-system get sts`（CNPG 不用它管实例） |

本集群里：

```bash
kubectl get nodes
# 6 个节点：3 control-plane + 3 worker

kubectl -n cnpg-system get cluster
# NAME        AGE    INSTANCES   READY   STATUS                     PRIMARY
# pg16-ceph   248d   2           2       Cluster in healthy state   pg16-ceph-4

kubectl -n cnpg-system get sts
# 没有 PostgreSQL 的 StatefulSet
```

> **CNPG 不用 StatefulSet 管理 PostgreSQL 实例，而是直接管理 Pod。**
> 这样它才能自己控制实例编号、主从角色、PVC 绑定、重建顺序和 switchover。

### 2.3 从 CR 到真实资源

```text
Cluster/pg16-ceph（期望状态）
        │
        ▼
CNPG Operator（controller + webhook）
        │
        ├─ Pod/pg16-ceph-3
        ├─ Pod/pg16-ceph-4
        ├─ Service/pg16-ceph-rw     → 当前 primary
        ├─ Service/pg16-ceph-ro     → 只读副本
        ├─ Service/pg16-ceph-r      → 任意实例
        ├─ PVC/pg16-ceph-3          (10Gi)
        ├─ PVC/pg16-ceph-3-wal      (5Gi)
        ├─ PVC/pg16-ceph-4          (10Gi)
        ├─ PVC/pg16-ceph-4-wal      (5Gi)
        ├─ Secret/pg16-ceph-ca
        ├─ Secret/pg16-ceph-server
        ├─ Secret/pg16-ceph-replication
        ├─ PDB/pg16-ceph-primary
        └─ Lease/pg16-ceph          → 当前 primary 持有
```

注意：

- `Backup`、`ScheduledBackup`、`ObjectStore` 是**独立的 CR**，不是 `Cluster` 的子对象；
- `Cluster` 只声明备份插件和 `ObjectStore` 引用，具体备份由 `Backup`/`ScheduledBackup` 触发；
- `Cluster` 本身不存数据，数据在 PVC（Ceph RBD）里；
- 删除 `Cluster` 是高风险操作，不等于“重启数据库”，会涉及整套实例和保留策略。

### 2.4 本集群的 `Cluster` 关键字段

```yaml
apiVersion: postgresql.cnpg.io/v1
kind: Cluster
metadata:
  name: pg16-ceph
  namespace: cnpg-system
spec:
  instances: 2
  imageName: ghcr.io/cloudnative-pg/postgresql:16.15

  storage:
    size: 10Gi
    storageClass: ceph-rbd-sc
  walStorage:
    size: 5Gi
    storageClass: ceph-rbd-sc

  bootstrap:
    initdb:
      database: n8n
      owner: n8nuser
      secret:
        name: pg-secret

  enableSuperuserAccess: false
  superuserSecret:
    name: pg-superuser-secret

  backup:
    target: prefer-standby

  plugins:
    - name: barman-cloud.cloudnative-pg.io
      enabled: true
      isWALArchiver: true
      parameters:
        barmanObjectName: pg16-ceph-store
        serverName: pg16-ceph
```

| 字段 | 含义 |
|---|---|
| `instances` | 实例数；本集群 2 个 |
| `imageName` | PostgreSQL 镜像，固定 `16.15`，不用浮动 tag |
| `storage` | 数据卷，10Gi，`ceph-rbd-sc` |
| `walStorage` | WAL 卷，5Gi，`ceph-rbd-sc` |
| `bootstrap.initdb` | 首次初始化数据库、owner、初始凭据 Secret |
| `enableSuperuserAccess` | 是否启用 `postgres` 超级用户密码；当前关闭 |
| `superuserSecret` | 超级用户密码 Secret；关闭时内容被忽略 |
| `backup.target: prefer-standby` | 优先在 standby 上做备份 |
| `plugins` | 启用 Barman Cloud Plugin，引用 `ObjectStore/pg16-ceph-store` |
| `primaryUpdateMethod` | 主库更新方式；本集群为 `switchover` |
| `primaryUpdateStrategy` | `unsupervised`，由 Operator 自动执行切换 |

### 2.5 `status` 才是“现在怎么样”

`spec` 是你想要的，`status` 是 Operator 观测到的：

```bash
kubectl -n cnpg-system get cluster pg16-ceph -o json | jq '.status'
```

当前关键字段：

| 字段 | 当前值 | 含义 |
|---|---|---|
| `phase` | `Cluster in healthy state` | 集群整体状态 |
| `currentPrimary` | `pg16-ceph-4` | 当前主库 |
| `targetPrimary` | `pg16-ceph-4` | 目标主库 |
| `instances` / `readyInstances` | `2` / `2` | 实例数与就绪数 |
| `writeService` | `pg16-ceph-rw` | 写入口 |
| `readService` | `pg16-ceph-r` | 任意实例入口 |
| `conditions` | `Ready`、`ContinuousArchiving`、`LastBackupSucceeded`、`Initialized`、`ConsistentSystemID` | 各类条件 |
| `certificates.expirations` | 见下文 | 证书到期时间 |

> **不要把 `status` 抄回 Git。**
> 它是 Operator 回写的运行时状态，ArgoCD 需要 `ignoreDifferences` 忽略，否则会永久 diff。

### 2.6 为什么不是 StatefulSet

StatefulSet 能提供稳定网络标识和有序启停，但 CNPG 需要更多控制：

- 自己决定谁是 primary、谁需要 promote/demote；
- 自己控制 PVC 的创建、克隆、重建；
- 自己执行 `pg_rewind`、switchover、failover；
- 自己管理实例编号和重建顺序；
- 自己把 `-rw` Service 指向当前 primary。

所以 CNPG 直接管理 Pod，并在每个 Pod 里运行 **Instance Manager**：

```text
Pod/pg16-ceph-4
├─ postgres                 → instance manager + PostgreSQL
├─ plugin-barman-cloud      → WAL 归档 / 备份 sidecar
└─ bootstrap-controller     → 首次 initdb/recovery（init container）
```

### 2.7 常见误解

| 误解 | 实际 |
|---|---|
| “`Cluster` 就是 Kubernetes 集群” | 它是 `postgresql.cnpg.io/v1` 的 CRD |
| “`Cluster` 是一个 StatefulSet” | CNPG 直接管理 Pod，不用 StatefulSet 管实例 |
| “改 `spec` 会立刻改数据库” | 先由 Operator reconcile，期间可能重启、切换、滚动 |
| “`Cluster` 里存着数据” | 数据在 PVC；`Cluster` 只存期望状态 |
| “删 `Cluster` 只是删配置” | 会删除/保留哪些资源取决于 finalizer 和保留策略，属于高危操作 |
| “`kubectl delete pod` 等于重启数据库” | 删 primary 会触发 failover；删 `Cluster` 是另一回事 |

> 想看完整的 reconcile 过程，继续读
> [cnpg-operator-how-it-works-2026-11-09.md](cnpg-operator-how-it-works-2026-11-09.md) 的 §3–§6。

---

## 3. 11 个 Secret 分别是什么

先按“谁管理、给谁用”分组：

| 组 | Secret | 谁管理 | 作用 |
|---|---|---|---|
| Operator 自身 | `cnpg-ca-secret` | Deployment/cnpg-controller-manager | Operator 内部 CA，签发 webhook 证书 |
| Operator 自身 | `cnpg-webhook-cert` | Deployment/cnpg-controller-manager | admission webhook 服务端证书 |
| PostgreSQL TLS | `pg16-ceph-ca` | Cluster/pg16-ceph | PostgreSQL 的 server CA + client CA |
| PostgreSQL TLS | `pg16-ceph-server` | Cluster/pg16-ceph | PostgreSQL 服务端 TLS |
| PostgreSQL TLS | `pg16-ceph-replication` | Cluster/pg16-ceph | 流复制客户端证书 |
| 业务凭据 | `pg-secret` | SealedSecret/pg-secret | initdb 业务 owner 凭据 |
| 业务凭据 | `pg-superuser-secret` | SealedSecret/pg-superuser-secret | `postgres` 超级用户密码（当前禁用） |
| 备份凭据 | `pg-backup-s3-creds` | SealedSecret/pg-backup-s3-creds | S3/Ceph RGW 访问凭据 |
| Barman 插件 | `barman-cloud-client-tls` | cert-manager Certificate | 插件 mTLS 客户端证书 |
| Barman 插件 | `barman-cloud-server-tls` | cert-manager Certificate | 插件 gRPC 服务端证书 |
| Barman 插件 | `plugin-barman-cloud-8tfddg42gf` | ArgoCD 管理的普通 Secret | 保存 sidecar 镜像地址 |

### 3.1 Operator 自身

#### `cnpg-ca-secret`

```text
type: Opaque
keys: ca.crt, ca.key
owner: Deployment/cnpg-controller-manager
```

这是 **CNPG Operator 自己的 CA**，不是 PostgreSQL 数据库的 CA。

它签发：

```text
cnpg-webhook-cert
```

验证：

```bash
kubectl -n cnpg-system get secret cnpg-webhook-cert \
  -o jsonpath='{.data.tls\.crt}' | base64 -d | \
  openssl x509 -noout -subject -issuer -dates
```

实际：

```text
subject=CN = cnpg-webhook-service.cnpg-system.svc
issuer=OU = cnpg-system, CN = cnpg-ca-secret
notAfter=Dec 26 05:50:36 2026 GMT
```

`ca.key` 是私钥，属于敏感信息，不要导出、不要提交 Git。

#### `cnpg-webhook-cert`

```text
type: kubernetes.io/tls
keys: tls.crt, tls.key
owner: Deployment/cnpg-controller-manager
```

这是 CNPG Operator 的 **admission webhook 服务端证书**，挂载在 Operator Pod 内：

```text
/run/secrets/cnpg.io/webhook
```

对应 Deployment 参数：

```text
--webhook-port=9443
```

如果它损坏或过期，典型现象是：

```text
failed calling webhook "vcluster.cnpg.io"
failed calling webhook "mcluster.cnpg.io"
```

此时创建/修改 CNPG 资源会被 API Server 拒绝。

> **注意**：`cnpg-ca-secret` 和 `pg16-ceph-ca` 是两套完全独立的 CA。
> 前者管 webhook，后者管 PostgreSQL；不要互相替换。

---

### 3.2 PostgreSQL 集群 TLS

这三个 Secret 的 owner 都是：

```text
Cluster/pg16-ceph
```

说明它们由 CNPG 的 Cluster controller 管理，不是 cert-manager 管的。

#### `pg16-ceph-ca`

```text
type: Opaque
keys: ca.crt, ca.key
owner: Cluster/pg16-ceph
```

它是 `pg16-ceph` 这个 PostgreSQL 集群的 **内部 CA**，一份 Secret 同时承担：

```text
serverCASecret: pg16-ceph-ca
clientCASecret: pg16-ceph-ca
```

它签发：

```text
pg16-ceph-server        服务端证书
pg16-ceph-replication   流复制客户端证书
```

在 PostgreSQL Pod 里可以看到落盘文件：

```bash
kubectl -n cnpg-system exec pg16-ceph-4 -c postgres -- \
  ls -l /controller/certificates
```

实际：

```text
client-ca.crt
server-ca.crt
server.crt
server.key
streaming_replica.crt
streaming_replica.key
```

`client-ca.crt` / `server-ca.crt` 都来自 `pg16-ceph-ca`。

#### `pg16-ceph-server`

```text
type: kubernetes.io/tls
keys: tls.crt, tls.key
owner: Cluster/pg16-ceph
```

这是 PostgreSQL 的 **服务端 TLS 证书**。

实际证书信息：

```text
subject=CN = pg16-ceph-rw
issuer=OU = cnpg-system, CN = pg16-ceph
notAfter=Feb  6 09:49:54 2027 GMT
```

SAN 覆盖读写/只读/任意实例 Service：

```text
pg16-ceph-rw
pg16-ceph-rw.cnpg-system
pg16-ceph-rw.cnpg-system.svc
pg16-ceph-rw.cnpg-system.svc.cluster.local

pg16-ceph-r
pg16-ceph-r.cnpg-system
pg16-ceph-r.cnpg-system.svc
pg16-ceph-r.cnpg-system.svc.cluster.local

pg16-ceph-ro
pg16-ceph-ro.cnpg-system
pg16-ceph-ro.cnpg-system.svc
pg16-ceph-ro.cnpg-system.svc.cluster.local
```

应用用 `sslmode=verify-full` 连接时，需要：

```text
sslrootcert = pg16-ceph-ca 的 ca.crt
```

CNPG 会自动把 CA 和 server 证书落到 Pod 内，供 PostgreSQL 使用。

#### `pg16-ceph-replication`

```text
type: kubernetes.io/tls
keys: tls.crt, tls.key
owner: Cluster/pg16-ceph
```

这是 **流复制客户端证书**，不是给业务应用用的。

实际证书：

```text
subject=CN = streaming_replica
extendedKeyUsage = TLS Web Client Authentication
```

用途：

```text
备库 -> 主库 的 streaming replication
备库用 streaming_replica 证书做客户端认证
主库用 pg16-ceph-ca 验证它
```

Pod 内对应文件：

```text
/controller/certificates/streaming_replica.crt
/controller/certificates/streaming_replica.key
```

#### 证书到期时间

```bash
kubectl -n cnpg-system get cluster pg16-ceph \
  -o jsonpath='{.status.certificates.expirations}' | jq
```

当前：

| Secret | 到期时间 |
|---|---|
| `pg16-ceph-ca` | `2026-12-26 05:51:03 UTC` |
| `pg16-ceph-replication` | `2026-12-26 05:51:03 UTC` |
| `pg16-ceph-server` | `2027-02-06 09:49:54 UTC` |

2026-12-08 距 CA/replication 到期约 **18 天**。

CNPG 应该会自动轮换，但这几天要主动确认：

```bash
kubectl -n cnpg-system get cluster pg16-ceph \
  -o jsonpath='{.status.certificates.expirations}' | jq

kubectl -n cnpg-system logs deploy/cnpg-controller-manager --tail=300 | \
  grep -iE 'certificate|rotate|expire'
```

**不要手动删除证书 Secret。** 先看 Operator 日志和证书轮换逻辑，否则可能把 webhook 或复制一起弄坏。

---

### 3.3 业务凭据与备份凭据

#### `pg-secret`

```text
type: kubernetes.io/basic-auth
keys: username, password
owner: SealedSecret/pg-secret
```

它是 `pg16-ceph` 集群 **initdb 时业务 owner 的初始凭据**。

Cluster spec：

```yaml
bootstrap:
  initdb:
    database: n8n
    owner: n8nuser
    secret:
      name: pg-secret
```

实际用户名：

```text
n8nuser
```

用途：

- CNPG 初始化集群时，创建 `n8nuser` 角色和 `n8n` 数据库；
- 业务应用用这个用户名/密码连接 PostgreSQL；
- 密码由 SealedSecret 管理，不要手工改 Secret。

> `bootstrap.initdb.secret` 是**初始化凭据**。
> 后续改密码要用数据库/CNPG 的声明式角色管理，不要指望只改 Kubernetes Secret 就自动 `ALTER ROLE`。

#### `pg-superuser-secret`

```text
type: kubernetes.io/basic-auth
keys: username, password
owner: SealedSecret/pg-superuser-secret
```

实际用户名：

```text
postgres
```

Cluster spec：

```yaml
superuserSecret:
  name: pg-superuser-secret
```

但当前：

```yaml
enableSuperuserAccess: false
```

CNPG 对这个开关的定义是：

> 关闭时，Operator 会忽略 `SuperuserSecret` 的内容，
> 并把 `postgres` 用户的密码置空（`NULL`）。

所以当前这个 Secret **虽然存在，但不生效**：

```text
postgres 用户当前不能拿这个密码登录
```

如果确实需要超级用户访问，才把：

```yaml
spec.enableSuperuserAccess: true
```

打开。生产环境不建议长期开启；日常业务只用 `pg-secret` 里的 `n8nuser`。

#### `pg-backup-s3-creds`

```text
type: Opaque
keys: ACCESS_KEY_ID, ACCESS_SECRET_KEY
owner: SealedSecret/pg-backup-s3-creds
labels: cnpg.io/cluster=pg16-ceph
```

这是备份对象存储的凭据，被 `ObjectStore` 引用：

```bash
kubectl -n cnpg-system get objectstore pg16-ceph-store -o yaml
```

关键内容：

```yaml
destinationPath: s3://pg-backups/
endpointURL: http://10.0.0.31:7480
s3Credentials:
  accessKeyId:
    name: pg-backup-s3-creds
    key: ACCESS_KEY_ID
  secretAccessKey:
    name: pg-backup-s3-creds
    key: ACCESS_SECRET_KEY
retentionPolicy: 30d
```

用途：

```text
CNPG Barman Cloud Plugin 把 WAL 和基础备份写到 Ceph RGW 的 pg-backups bucket
```

Cluster 里对应：

```yaml
plugins:
  - name: barman-cloud.cloudnative-pg.io
    isWALArchiver: true
    parameters:
      barmanObjectName: pg16-ceph-store
      serverName: pg16-ceph
```

如果这个 Secret 错了，典型现象是：

- WAL 归档失败；
- `ContinuousArchiving` 条件变 false；
- `Backup` 进入 `failed`；
- `ObjectStore.status.serverRecoveryWindow` 不前进。

---

### 3.4 Barman Cloud 插件

#### `barman-cloud-client-tls`

```text
type: kubernetes.io/tls
owner: cert-manager Certificate/barman-cloud-client
       （Secret 本身无 ownerReference，靠 cert-manager.io/certificate-name 注解关联）
issuer: selfsigned-issuer
usages: client auth
duration: 90d
renewBefore: 15d
```

这是 Barman Cloud 插件的 **mTLS 客户端证书**，挂载到：

```text
/client/tls.crt
/client/tls.key
```

对应 Deployment 参数：

```text
--client-cert=/client/tls.crt
```

#### `barman-cloud-server-tls`

```text
type: kubernetes.io/tls
owner: cert-manager Certificate/barman-cloud-server
issuer: selfsigned-issuer
usages: server auth
dnsNames: barman-cloud
duration: 90d
renewBefore: 15d
```

这是 Barman Cloud 插件的 **gRPC 服务端证书**，挂载到：

```text
/server/tls.crt
/server/tls.key
```

对应：

```text
--server-cert=/server/tls.crt
--server-key=/server/tls.key
--server-address=:9090
```

Service：

```text
barman-cloud.cnpg-system.svc:9090
```

实际：

```text
Service/barman-cloud   ClusterIP 10.111.119.57:9090
EndpointSlice          -> 10.244.5.49:9090
```

它们和 PostgreSQL 的 `pg16-ceph-*` 证书是两套东西：

```text
pg16-ceph-*        PostgreSQL 数据库 TLS / 流复制
barman-cloud-*-tls Barman 插件 gRPC 的 mTLS
```

#### `plugin-barman-cloud-8tfddg42gf`

```text
type: Opaque
keys: SIDECAR_IMAGE
owner: 无 ownerReference，ArgoCD tracking 注解
```

实际内容：

```text
SIDECAR_IMAGE=ghcr.io/cloudnative-pg/plugin-barman-cloud-sidecar:v0.15.1
```

它**不是凭据**，只是保存 sidecar 镜像地址。

Barman Cloud Deployment 里：

```yaml
env:
  - name: SIDECAR_IMAGE
    valueFrom:
      secretKeyRef:
        name: plugin-barman-cloud-8tfddg42gf
        key: SIDECAR_IMAGE
```

用途：

```text
CNPG 在 PostgreSQL Pod 里注入 Barman Cloud sidecar，
用于 WAL 归档、基础备份、恢复
```

名字后面的 `8tfddg42gf` 是 chart/ArgoCD 生成的随机后缀，不是固定名字。

---

### 3.5 四套证书不要混

| 证书 | 签发者 | 用途 | 谁验证 |
|---|---|---|---|
| `cnpg-webhook-cert` | `cnpg-ca-secret` | CNPG admission webhook 服务端 TLS | kube-apiserver |
| `pg16-ceph-server` | `pg16-ceph-ca` | PostgreSQL 服务端 TLS | 数据库客户端 |
| `pg16-ceph-replication` | `pg16-ceph-ca` | 流复制客户端认证 | 主库 |
| `barman-cloud-client/server-tls` | cert-manager `selfsigned-issuer` | Barman 插件 gRPC mTLS | Barman 插件 |

最容易混的两组：

```text
cnpg-ca-secret    ≠ pg16-ceph-ca
pg16-ceph-*       ≠ barman-cloud-*-tls
```

### 3.6 三个“不要”

1. **不要直接 `kubectl edit secret` 改 SealedSecret 管理的 Secret**
   `pg-secret`、`pg-superuser-secret`、`pg-backup-s3-creds` 都带
   `sealedsecrets.bitnami.com/managed=true`。手工改会被下一次 reconcile 覆盖，或者造成 GitOps 漂移。

2. **不要在 `enableSuperuserAccess: false` 时使用 `pg-superuser-secret`**
   Operator 会忽略它并把 `postgres` 密码置空。需要超级用户时，先显式打开开关。

3. **不要手工删除 `cnpg-ca-secret` / `cnpg-webhook-cert` / `pg16-ceph-*`**
   这些由 Operator 或 cert-manager 管理。删掉不会“重置”，只会让 webhook、TLS 或流复制失败。

### 3.7 只读查看命令（不会打印值）

```bash
# Secret 名称、类型、keys、owner
kubectl -n cnpg-system get secret -o json | jq -r '
  .items[] |
  [.metadata.name, .type, ((.data // {}) | keys | join(",")),
   ((.metadata.ownerReferences // []) | map(.kind + "/" + .name) | join(","))]
  | @tsv' | column -t -s $'\t'

# 证书主题、签发者、到期时间
kubectl -n cnpg-system get secret pg16-ceph-server \
  -o jsonpath='{.data.tls\.crt}' | base64 -d | \
  openssl x509 -noout -subject -issuer -dates -ext subjectAltName

# 谁引用了这些 Secret
kubectl -n cnpg-system get cluster pg16-ceph -o yaml | \
  grep -E 'secret|Secret|barman|superuser|certificate'

# Barman 证书
kubectl -n cnpg-system get certificate barman-cloud-client barman-cloud-server -o wide
```

---

## 4. 两个 webhook：GitLab webhook vs CNPG webhook

### 4.1 一张表看清

| | GitLab webhook | CNPG admission webhook |
|---|---|---|
| 类型 | **事件回调** | **Kubernetes 准入控制** |
| 谁发起 | GitLab | `kube-apiserver` |
| 调谁 | 你配置的 HTTP URL | `cnpg-webhook-service:443` → Operator `:9443` |
| 目的 | 通知“代码 push 了”，触发 CI/CD | 在资源写入 etcd 前校验/改值 |
| 是否需要外部可达 | 需要，GitLab 要能访问到 URL | 不需要，集群内部可达即可 |
| 配置位置 | GitLab 项目 Settings → Webhooks | `ValidatingWebhookConfiguration` / `MutatingWebhookConfiguration` |
| 认证 | Secret Token / TLS | TLS + CA（`cnpg-ca-secret`） |
| 失败后果 | 流水线不触发 | CNPG 资源创建/更新被拒绝 |

一句话：

```text
GitLab webhook：对外收事件
CNPG webhook：对内管资源
```

### 4.2 GitLab webhook：事件回调

本集群 compassio 的真实链路：

```text
GitLab push main
   │ HTTP POST
   ▼
http://el-deeptutor.internal/compassio-el
   │
   ▼
Traefik VIP 10.0.0.252:80
   │
   ▼
Ingress cicd/compassio-el
   │
   ▼
Service el-compassio-listener 10.97.118.111:8080
   │
   ▼
Tekton EventListener compassio-listener
   │ gitlab interceptor 校验 gitlab-webhook-secret
   │ CEL 过滤 body.object_kind == 'push' && body.ref == 'refs/heads/main'
   ▼
PipelineRun
```

对应资源：

```bash
kubectl get ingress -n cicd compassio-el -o wide
kubectl get eventlistener -n cicd compassio-listener
kubectl get svc -n cicd el-compassio-listener
```

关键点：

- GitLab 只需要能访问 `el-deeptutor.internal` / `10.0.0.252`；
- 暴露的只是**一个特定 HTTP 端点**，不是整个 Kubernetes API；
- 真正决定权限的是 Ingress、EventListener 的 ServiceAccount 和 TriggerTemplate；
- 完整链路见
  [webhook-input-and-cluster-assets.md](../../10-cicd-delivery/notes/webhook-input-and-cluster-assets.md)
  和 [tokens-webhooks.md](../../03-gitlab/tokens-webhooks.md)。

### 4.3 CNPG webhook：准入控制

```text
kubectl apply -f cluster.yaml
        │
        ▼
kube-apiserver
        │ 写入 etcd 之前
        ▼
cnpg-webhook-service.cnpg-system.svc:443
        │
        ▼
cnpg-controller-manager Pod :9443
        │
        ▼
AdmissionReview
  ├─ allowed: true/false
  └─ patch（仅 mutating）
```

本集群实际配置：

```bash
kubectl get validatingwebhookconfiguration cnpg-validating-webhook-configuration -o json | jq -r '
  .webhooks[] |
  "\(.name)  \(.clientConfig.service.namespace)/\(.clientConfig.service.name):\(.clientConfig.service.port)\(.clientConfig.service.path)  failurePolicy=\(.failurePolicy)"'
```

Validating（5 个）：

| Webhook | 资源 | 操作 |
|---|---|---|
| `vbackup.cnpg.io` | `backups` | CREATE, UPDATE |
| `vcluster.cnpg.io` | `clusters` | CREATE, UPDATE |
| `vdatabase.cnpg.io` | `databases` | CREATE, UPDATE |
| `vpooler.cnpg.io` | `poolers` | CREATE, UPDATE |
| `vscheduledbackup.cnpg.io` | `scheduledbackups` | CREATE, UPDATE |

Mutating（4 个）：

| Webhook | 资源 | 操作 |
|---|---|---|
| `mbackup.cnpg.io` | `backups` | CREATE, UPDATE |
| `mcluster.cnpg.io` | `clusters` | CREATE, UPDATE |
| `mdatabase.cnpg.io` | `databases` | CREATE, UPDATE |
| `mscheduledbackup.cnpg.io` | `scheduledbackups` | CREATE, UPDATE |

共同点：

```text
failurePolicy = Fail
timeoutSeconds = 10
sideEffects = None
matchPolicy = Equivalent
```

Service 和后端：

```bash
kubectl -n cnpg-system get svc cnpg-webhook-service -o wide
kubectl -n cnpg-system get endpointslice -l kubernetes.io/service-name=cnpg-webhook-service -o wide
```

实际：

```text
Service/cnpg-webhook-service   ClusterIP 10.108.43.21:443
EndpointSlice                  -> 10.244.5.17:9443
```

这个 Service 是 **ClusterIP**，没有 Ingress，也没有 NodePort/LoadBalancer。

### 4.4 CNPG 为什么要搞 webhook

一句话：

> **CRD 的 OpenAPI schema 只能做字段级校验，做不了复杂的跨字段校验、默认值和不可变字段保护；而 controller 只能等对象写进 etcd 之后再“事后补救”。**

具体有五个原因。

#### 1. 在写入 etcd 之前拒绝非法配置

如果只靠 controller：

```text
对象先写进 etcd
→ controller 发现不对
→ 设置 status / 报错
→ 但非法对象已经存在
→ GitOps 会一直重试
```

有了 validating webhook：

```text
kube-apiserver 先调用 webhook
→ webhook 返回 allowed: false
→ 对象根本进不了 etcd
→ kubectl apply 立刻报错
```

这就是“fail fast”。

#### 2. 做 CRD schema 表达不了的跨字段校验

例如：

- `backup` 和 `plugins` 是否冲突；
- `bootstrap.recovery` 和 `externalClusters` 是否匹配；
- `Pooler` 引用的 Cluster 是否存在；
- `Database` 的 owner 是否合法；
- `ScheduledBackup` 的 cron 和保留策略是否合理；
- `storage` 缩小是否允许；
- `instances` 和 `minSyncReplicas` 是否矛盾；
- 某些字段创建后是否允许修改。

这些都需要 webhook 里的 Go 代码做业务校验。

#### 3. Mutating webhook 负责默认值和规范化

Mutating webhook 可以在对象落库前修改它，例如：

- 填默认镜像；
- 填默认监控配置；
- 规范化字段；
- 给 plugin 补默认参数；
- 设置某些派生字段。

这样 controller 拿到的就是“已经补全”的对象，逻辑更简单。

本集群里 Operator 日志可以看到：

```text
Defaulting for Backup
Validation for Backup upon creation
Defaulting for Cluster
```

#### 4. 保护不可变字段

有些字段创建后不能改，比如：

- 存储类；
- 某些 bootstrap 配置；
- 某些 plugin 参数。

如果允许直接改，可能造成：

- controller 无法安全 reconcile；
- 数据目录/备份路径不一致；
- 集群进入半迁移状态。

Webhook 可以在 UPDATE 时直接拒绝：

```text
field is immutable
```

#### 5. 给用户即时反馈

没有 webhook 时：

```bash
kubectl apply -f cluster.yaml
# cluster created
kubectl get cluster
# STATUS: Setting up primary...
# 过一会变成错误
```

有 webhook 时：

```bash
kubectl apply -f cluster.yaml
# Error from server: admission webhook "vcluster.cnpg.io" denied the request:
# ...
```

用户马上知道配置错了。

### 4.5 `failurePolicy=Fail` 意味着什么

CNPG 的 webhook 是：

```text
failurePolicy=Fail
timeoutSeconds=10
```

含义：

```text
cnpg-controller-manager 不可用
→ kube-apiserver 调 webhook 失败
→ 创建/更新 Cluster、Backup、ScheduledBackup、Database、Pooler 被拒绝
```

注意：

- **已经运行的 PostgreSQL 不会因此停掉**；
- 数据面继续工作；
- 但 `kubectl apply` CNPG 资源、创建 Backup 等控制面操作会失败；
- 每个 webhook 最多等 10 秒。

所以 CNPG Operator 不是“可有可无”的组件。

本集群实际踩过：

```text
m01 rp_filter=1
→ CNPG webhook 请求被丢弃
→ 所有 Cluster 操作卡住、备份也一起失败
```

详见 [cnpg-upgrade-postmortem-2026-11-08.md](cnpg-upgrade-postmortem-2026-11-08.md) 的 §3.1，
以及 [enforce-rp-filter.sh](../scripts/enforce-rp-filter.sh)。

### 4.6 不要把 `cnpg-webhook-service` 暴露到集群外

它只需要 `kube-apiserver` 能访问。

不需要：

- Ingress；
- NodePort；
- LoadBalancer；
- 外部 DNS。

暴露出去没有收益，反而增加攻击面。

### 4.7 证书由 CNPG 自己管

```text
cnpg-ca-secret      → CA
cnpg-webhook-cert   → webhook 服务端证书
```

验证：

```bash
kubectl -n cnpg-system get secret cnpg-ca-secret \
  -o jsonpath='{.data.ca\.crt}' | base64 -d > /tmp/cnpg-ca.crt
kubectl -n cnpg-system get secret cnpg-webhook-cert \
  -o jsonpath='{.data.tls\.crt}' | base64 -d > /tmp/cnpg-webhook.crt

openssl verify -CAfile /tmp/cnpg-ca.crt /tmp/cnpg-webhook.crt
```

实际：

```text
/tmp/cnpg-webhook.crt: OK
```

`ValidatingWebhookConfiguration.clientConfig.caBundle` 是 API Server 侧的信任材料，
由 CNPG 维护。排障时以它为准，不要手工改，也不要和 Secret 做简单的文件哈希对比。

如果这两个 Secret 被删/损坏：

```text
kube-apiserver 无法验证 webhook 证书
→ CNPG 资源创建/更新失败
```

不要手动删，等 Operator 轮换。

---

## 5. 排障时先查哪一层

| 现象 | 先查 | 再看 |
|---|---|---|
| `kubectl apply` CNPG 资源报 `failed calling webhook` | Operator Pod、`cnpg-webhook-service` EndpointSlice | `cnpg-webhook-cert`、`cnpg-ca-secret`、节点 `rp_filter` |
| GitLab push 后没有 PipelineRun | GitLab webhook 投递记录、Ingress `compassio-el` | EventListener、`gitlab-webhook-secret`、CEL 过滤 |
| 应用连不上 PostgreSQL | `pg16-ceph-rw` Service、EndpointSlice | Cilium 数据面、PostgreSQL TLS、`pg-secret` |
| 备份失败 | `ObjectStore`、`pg-backup-s3-creds` | `ContinuousArchiving`、Barman 插件日志、S3 bucket |
| 证书快到期 | `Cluster.status.certificates.expirations` | Operator 轮换日志、cert-manager Certificate |
| 不知道某个 Secret 干什么 | 本文 §3、`ownerReferences`、`kubectl explain` | 引用它的 CR/Deployment |

网络层排查可以配合：

- [11-service-endpointslice-kube-proxy-vs-cilium.md](../../07-networking/11-service-endpointslice-kube-proxy-vs-cilium.md)
- [12-service-dns-endpoint-troubleshooting.md](../../07-networking/12-service-dns-endpoint-troubleshooting.md)
- [10-network-troubleshooting.md](../../07-networking/10-network-troubleshooting.md)

---

## 6. 运维检查清单

### 6.1 Cluster 健康

```bash
kubectl -n cnpg-system get cluster pg16-ceph -o wide
kubectl -n cnpg-system get pods -l cnpg.io/cluster=pg16-ceph -o wide
kubectl -n cnpg-system get cluster pg16-ceph -o json | jq '{
  phase: .status.phase,
  primary: .status.currentPrimary,
  ready: .status.readyInstances,
  conditions: [.status.conditions[] | {type, status, reason}]
}'
```

### 6.2 Secret 盘点（不打印值）

```bash
kubectl -n cnpg-system get secret -o json | jq -r '
  .items[] |
  [.metadata.name, .type, ((.data // {}) | keys | join(",")),
   ((.metadata.ownerReferences // []) | map(.kind + "/" + .name) | join(","))]
  | @tsv' | column -t -s $'\t'
```

### 6.3 证书到期

```bash
kubectl -n cnpg-system get cluster pg16-ceph \
  -o jsonpath='{.status.certificates.expirations}' | jq
kubectl -n cnpg-system get certificate barman-cloud-client barman-cloud-server -o wide
```

### 6.4 Webhook 健康

```bash
kubectl get validatingwebhookconfiguration cnpg-validating-webhook-configuration -o wide
kubectl get mutatingwebhookconfiguration cnpg-mutating-webhook-configuration -o wide
kubectl -n cnpg-system get svc cnpg-webhook-service -o wide
kubectl -n cnpg-system get endpointslice -l kubernetes.io/service-name=cnpg-webhook-service -o wide
kubectl -n cnpg-system logs deploy/cnpg-controller-manager --tail=300 | \
  grep -iE 'webhook|defaulting|validation|certificate'
```

### 6.5 备份与恢复窗口

```bash
kubectl -n cnpg-system get objectstore pg16-ceph-store -o json | jq '.status'
kubectl -n cnpg-system get backup,scheduledbackup
```

不要只看 `ContinuousArchiving=True`，还要确认：

- S3 里同时有 base backup 和 WAL；
- `serverRecoveryWindow` 在前进；
- 做过一次真实恢复演练。

---

## 7. 一句话总结

> **`Cluster` 是 CNPG 的数据库集群 CRD，Operator 把它变成 Pod、Service、PVC、Secret、PDB 和 Lease。**
>
> **11 个 Secret 分四组：Operator 的 CA/webhook 证书、PostgreSQL 的 CA/server/replication 证书、业务与备份凭据、Barman 插件的 mTLS 与 sidecar 镜像。**
>
> **GitLab webhook 是“事件回调”，CNPG webhook 是“Kubernetes 准入控制”；一个对外收 push，一个对内管资源。**
