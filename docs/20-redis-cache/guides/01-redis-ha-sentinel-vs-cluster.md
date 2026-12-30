# 01 · Redis 高可用：主从 + Sentinel vs Redis Cluster 实测

> **实测时间**：2026-12-30（UTC）  
> **实验环境**：kubeadm Kubernetes `v1.35.9`，3 control-plane + `worker01/02/03`；containerd `2.3.2`；Chaos Mesh `2.7.0`；Redis `7.4.12`（`redis:7.4-alpine`）  
> **边界**：不修改集群已有的 `deeptutor/redis`、`compassio/compassio-redis`、`argocd/argocd-redis`；所有实验资源隔离在 `redis-lab` namespace，实验结束后整体清理。  
> **证据**：原始输出在 [`../assets/results/`](../assets/results/)，清单位于本文末尾。

---

## 1. 目标与现有 Redis 基线

本章要回答三个问题：

1. 现有 Redis 是什么形态？如果要做高可用，基线配置是什么？
2. Kubernetes 里用 **主从 + Sentinel** 或 **Redis Cluster**，到底怎么部署、怎么发现 master、故障切换要多久？
3. 两种方案各自的代价是什么？为什么本实验里 Cluster 的 PodKill 没有触发切换，反而丢了数据？

### 1.1 现有 Redis 盘点（只读）

采集命令与完整输出见 [`existing-redis-inventory.txt`](../assets/results/existing-redis-inventory.txt)，Deployment/PVC YAML 见 [`../assets/configs/existing-redis/`](../assets/configs/existing-redis/)。三套实例全部是 **单副本 standalone**（`role:master`、`connected_slaves:0`），没有高可用能力：

| 实例 | 镜像 / 版本 | 节点 | 内存策略 | 持久化 | 当前 keys | 备注 |
|---|---|---|---|---|---|---|
| `deeptutor/redis` | `192.168.67.202:8443/deeptutor/redis:7.4-alpine` / `7.4.12` | worker03 | `maxmemory 400mb` + `noeviction` | `appendonly yes`、`appendfsync everysec`、有 RDB save | 3 | PVC `redis-data` 2Gi `ceph-rbd-sc` |
| `compassio/compassio-redis` | `redis:7-alpine` / `7.4.12` | worker02 | `maxmemory 384mb` + `allkeys-lru` | `appendonly no`、仅默认 RDB save | 2（均带 TTL） | 无 PVC，重启即丢缓存 |
| `argocd/argocd-redis` | `ecr-public.aws.com/docker/library/redis:8.6.4-alpine` / `8.6.4` | worker03 | `maxmemory 0`（无限制）+ `noeviction` | `appendonly no`、`save ""` | 142（均带 TTL） | 有 `requirepass`；ArgoCD 自己会重建/重连 |

> 表中 keys 为只读盘点时快照；实验清理前复核（[`09-existing-redis-after.txt`](../assets/results/09-existing-redis-after.txt)）三套仍为 `1/1 Running`、`role:master`、`connected_slaves:0`，key 数分别为 3 / 3 / 140（业务写入与 TTL 自然波动），配置未改动。  
> 结论：三套都是单实例，节点或 Pod 故障都会直接中断对应服务；本实验以 `7.4.12` 为版本基线，在 `redis-lab` 中验证两种 HA 方案。

### 1.2 实验资源基线

- 用户侧客户端 `cache-lab` 使用标准库 RESP 客户端，通过 3 个 Sentinel 的 FQDN 发现 master（详见 guide 02/03）。
- 所有数据和 Sentinel Pod 通过 `nodeAffinity` 排除 control-plane，并用 `podAntiAffinity` / 调度分散到 3 个 worker（Chaos Mesh daemon 只跑在 worker 上）。
- 存储使用集群已有 `nfs-sc`（实验 PVC 很小，仅用于 `nodes.conf` / `sentinel.conf`）。
- 统一密码在 `Secret redis-auth`（实验密码 `RedisLabPass2026`，仅实验使用）。
- 部署清单：[`00-namespace.yaml`](../assets/manifests/00-namespace.yaml)、[`01-sentinel-stack.yaml`](../assets/manifests/01-sentinel-stack.yaml)、[`02-cluster-stack.yaml`](../assets/manifests/02-cluster-stack.yaml)。

---

## 2. 方案一：主从复制 + Sentinel

### 2.1 原理

**主从复制（异步）**

- replica 启动时向 master 发送 `REPLICAOF`，master 做一次 RDB 全量同步，然后持续发送复制流。
- 复制是异步的：master 在写成功但尚未同步给 replica 时宕机，这部分写入会丢失（RPO > 0）。
- replica 默认 `replica-read-only yes`，可以分担读，但缓存客户端必须注意读写分离的一致性。

**Sentinel**

- 至少 3 个 Sentinel（奇数，quorum 2），持续 `PING` master 和 replica。
- 单个 Sentinel 超过 `down-after-milliseconds` 没收到 master 有效响应 → **主观下线（sdown）**；达到 quorum 的其他 Sentinel 也同意 → **客观下线（odown）**。
- 选出一个 Sentinel leader（Raft 式投票、epoch 递增），从 replica 中挑一个（优先级、复制 offset、runid）执行 `REPLICAOF NO ONE` 提升为 master。
- 向其余 replica 发送新的 `REPLICAOF <new-master>`，最后把 `switch-master` 配置广播给所有 Sentinel。
- 客户端不连固定 IP，而是查询 `SENTINEL get-master-addr-by-name <masterName>`，再连接返回的地址；发生错误/READONLY 时重新查询。
- 关键配置：`requirepass`（客户端密码）、`masterauth` / `sentinel auth-pass`（访问 master 和 Sentinel 本身的密码）、`resolve-hostnames yes` + `announce-hostnames yes`（K8s 下使用 FQDN）。

### 2.2 K8s 部署拓扑

```
client (cache-lab) ── SENTINEL get-master-addr-by-name mymaster
        │
        ├── sentinel-0 / sentinel-1 / sentinel-2  (StatefulSet, 3 个，PVC 持久化 sentinel.conf)
        │
        └── redis-sentinel-0 (初始 master) / -1 / -2 (StatefulSet, 2 个 replica，PVC 挂 /data)
```

| 资源 | 配置 |
|---|---|
| `StatefulSet redis-sentinel` | 3 副本，`redis-sentinel-0` 初始 master，`-1/-2` 初始 replica；`--replicaof <master FQDN> 6379` |
| `StatefulSet sentinel` | 3 副本；initContainer 用模板生成 `/data/sentinel.conf`，PVC 已存在时不覆盖，保留 Sentinel 运行中写入的状态 |
| 发现方式 | `sentinel-0/1/2.sentinel-headless.redis-lab.svc.cluster.local:26379`，headless Service `publishNotReadyAddresses: true` |
| 数据 Pod 参数 | `requirepass` + `masterauth`、`appendonly no`、`save ""`、`maxmemory 200mb`、`noeviction`、slowlog 阈值 10ms/256 条 |
| Sentinel 参数 | `quorum 2`、`down-after-milliseconds 5000`、`failover-timeout 60000`、`parallel-syncs 1`、`resolve-hostnames yes`、`announce-hostnames yes` |
| 重启自愈逻辑 | `start-redis.sh` 启动时先问 Sentinel 当前 master：如果自己就是 master 或以 replica 身份跟随；Sentinel 不可用时回退到确定性启动角色 |

### 2.3 部署验证（实测）

部署后 3 个数据 Pod + 3 个 Sentinel 全部 Running，分布在 `worker01/02/03`；完整输出见 [`00-baseline-lab.txt`](../assets/results/00-baseline-lab.txt)。

```text
# 初始角色
redis-sentinel-0: role:master, connected_slaves:2
redis-sentinel-1: role:slave, master_host:redis-sentinel-0.redis-sentinel-headless...
redis-sentinel-2: role:slave, master_host:redis-sentinel-0.redis-sentinel-headless...

# Sentinel 视图（sentinel-0）
SENTINEL get-master-addr-by-name mymaster
  -> redis-sentinel-0.redis-sentinel-headless.redis-lab.svc.cluster.local
     6379
SENTINEL master mymaster fields:
  flags=master, quorum=2, num-slaves=2, num-other-sentinels=2,
  config-epoch=0, down-after-milliseconds=5000, failover-timeout=60000
```

---

## 3. 方案二：Redis Cluster

### 3.1 原理

- 集群把 key 空间映射为 **16384 个 hash slot**：`slot = CRC16(key) mod 16384`。
- 每个 master 负责一部分 slot；每个 master 至少配 1 个 replica。本实验 `--cluster create ... --cluster-replicas 1` 得到 3 主 3 从。
- 客户端访问任意节点，节点如果发现 key 不在自己槽位，返回 `MOVED <slot> <ip>:<port>`（槽位迁移时是 `ASK`）；智能客户端缓存 slot 映射表，直接访问正确节点。
- 节点之间通过 cluster bus（端口 `16379` = `port + 10000`）gossip 通信；`cluster-node-timeout` 用于判断节点失效。
- master 故障时，它的 replica 通过 gossip 检测到 master `fail` 后发起选举，获得多数 master 投票后提升自己，接管对应槽位。
- K8s 关键配置：
  - `--cluster-announce-ip "$POD_IP"`：Pod IP 变化后节点仍能被集群内其他节点/客户端访问；
  - headless Service + `publishNotReadyAddresses: true`：初始化阶段 Pod 未 Ready 也能解析；
  - PVC 保存 `/data/nodes.conf`（cluster-config-file），Pod 重启后保留 node ID / slot 归属；
  - init Job 使用 `redis-cli --cluster create ... --cluster-replicas 1 --cluster-yes`，并做幂等检查（`cluster_state=ok` 就退出）。

### 3.2 K8s 部署拓扑

```
redis-cluster-0 (master, 0-5460)      replica: redis-cluster-4
redis-cluster-1 (master, 5461-10922)  replica: redis-cluster-5
redis-cluster-2 (master, 10923-16383) replica: redis-cluster-3
```

实测基线（`00-baseline-lab.txt`）：

```text
cluster_state:ok
cluster_slots_assigned:16384
cluster_slots_ok:16384
cluster_known_nodes:6
cluster_size:3
cluster_require_full_coverage:no
cluster_node_timeout:5000
```

> 注意：实验 Pod 只把 `nodes.conf` 放在 PVC 上，Redis 数据本身 `appendonly no`、`save ""`（纯内存）。这个选择让后续 PodKill 实验暴露出了一个非常关键的数据丢失问题。

---

## 4. 故障注入实测（Chaos Mesh）

### 4.1 Sentinel：PodKill 当前 master（`redis-sentinel-0`）

**注入清单**：[`../assets/manifests/chaos/01-podkill-sentinel-master.yaml`](../assets/manifests/chaos/01-podkill-sentinel-master.yaml)（`PodChaos action: pod-kill`，`gracePeriod: 0`）。

**时间线（UTC，来自 Sentinel 日志与状态轮询）**

| 时间 | 事件 |
|---|---|
| `08:02:11` 左右 | 应用 PodChaos，`redis-sentinel-0` 被删除；新 Pod 于 `08:02:12.270` 以新 IP `10.244.3.200` 启动 |
| 启动脚本 | `08:02:12.270` 新进程启动时 Sentinel 尚未完成切换，`get-master-addr-by-name` 仍返回旧 master FQDN（即自己），因此它**以 master 身份启动**（临时脑裂窗口） |
| `08:02:16.723` | `sentinel-2` 记录 `+sdown master` |
| `08:02:17.618` | `sentinel-0` 记录 `+selected-slave` 并选出 `10.244.4.200:6379`（`redis-sentinel-1`）作为新 master |
| `08:02:17.873` | `sentinel-2` 记录 `+odown master ... #quorum 2/2` |
| `08:02:18.438` | `sentinel-0` 记录 `+promoted-slave` |
| `08:02:18.831` | `sentinel-0` 记录 `+switch-master mymaster ... 10.244.4.200 6379`；其他 Sentinel 同步配置 |
| `08:02:44.087` | 重启的 `redis-sentinel-0` 被 Sentinel 改为 replica（日志 `Before turning into a replica...`） |

**切换后状态**（[`06-sentinel-failover-after.txt`](../assets/results/06-sentinel-failover-after.txt)）：

```text
sentinel-1 master view:
  ip=10.244.4.200, port=6379, flags=master, config-epoch=1, quorum=2
redis-sentinel-0: role:slave  master_host:10.244.4.200  master_link_status:up
redis-sentinel-1: role:master
redis-sentinel-2: role:slave  master_host:10.244.4.200  master_link_status:up
```

**客户端探针**（[`06-sentinel-failover-probe.json`](../assets/results/06-sentinel-failover-probe.json)，`GET /cache/12345`，每 200ms，持续 45s）：

| 指标 | 实测值 |
|---|---|
| 请求数 / 成功 / 错误 | 220 / 198 / 22 |
| HTTP 错误率 | **10.0%** |
| 首次错误 | 探针启动后 `3.14s`，HTTP 500，`connection closed by server` |
| 延迟 | avg 5.1ms，p95 5.5ms，p99 46.7ms，max 556.3ms |
| Sentinel 切换耗时 | 约 **7–8s**（`08:02:11` 注入 PodChaos → `08:02:18.831` `+switch-master`；sdown 5s + 选举/提升约 2s） |

**写路径验证**（[`06-sentinel-failover-write-check.txt`](../assets/results/06-sentinel-failover-write-check.txt)）：切换稳定后通过 app 执行 `/reset?flush=1` 和 `GET /cache/4242`，首次 miss 返回 `source:db`，再次请求 `source:cache`；`cache:4242` 同时出现在新 master `redis-sentinel-1` 与 old master（此时已是 replica）`redis-sentinel-0`，证明客户端写操作能在新 master 上完成并复制到 replica，app `/stats` 也显示 `redis_master = 10.244.4.200:6379`。

**这次实验暴露的三个真实问题（必须记录）**

1. **重启启动脚本竞态 / 临时脑裂窗口**：Pod 在 Sentinel 判定失败前就重启完成，启动脚本问 Sentinel 得到旧 FQDN，误以为自己仍是 master，并以空数据启动；约 32 秒后才被 Sentinel 纠正为 replica。普通客户端读可能落到这个“临时 master”并读到空数据；若应用直接写它，会产生双写。生产应配合 AOF/RDB 持久化 + 启动时等待 Sentinel 共识/至少校验数据与角色，或让 Pod 重启后默认以 replica 身份加入并等待 Sentinel 重新配置。
2. **Sentinel 视图出现重复 replica 记录**：重启后的节点同时以 IP `10.244.3.200:6379` 和 FQDN `redis-sentinel-0.redis-sentinel-headless...:6379` 出现在 `SENTINEL replicas` 里（同一个 runid），导致 `num-slaves=3`。这是启用 `resolve-hostnames/announce-hostnames` 且节点重启换 IP/FQDN 表示不一致时的现象，做容量/健康判断时要用 `runid` 去重，不能只看 `num-slaves`。
3. **探针 GET 返回 200 不能证明写路径已切到新 master**：app 只连 Sentinel 返回的 master，不读 replica；但旧 `redis-sentinel-0` 在 `08:02:12.270` 重启后、Sentinel 在 `08:02:44.087` 把它转成 replica 之前，它一直以**空数据的临时 master**接受读写。app 重连到它后，GET miss 会回源 DB 再 `SETEX`，照样返回 200（`source:db`），但这些写入随后会随着它变成 replica、全量同步新 master 而被覆盖丢失。本次用 Sentinel 角色输出 + `08:08` 的独立写路径验证（`cache:4242` 同时出现在新 master 与旧 replica 上，`/stats.redis_master=10.244.4.200`）补上了证据；生产探针应使用写操作或显式校验 role/READONLY，并监控临时脑裂窗口。

### 4.2 Cluster：PodKill master（`redis-cluster-0`）——没有发生切换

**注入清单**：[`../assets/manifests/chaos/03-podkill-cluster-master.yaml`](../assets/manifests/chaos/03-podkill-cluster-master.yaml)（`PodChaos action: pod-kill`，目标 `redis-cluster-0`，负责槽位 `0-5460`，副本为 `redis-cluster-4`）。

**实测结果（与预期相反，但这是重要发现）**

- Pod 删除后在约 2 秒内重启成功，新 IP `10.244.3.201`；由于 PVC 保存了 `nodes.conf`，它保留原 node ID 并重新认领 `0-5460` 槽位。
- `cluster-node-timeout=5000ms`，集群还没来得及把旧节点标记为 fail，新节点已经回来，因此 replica `redis-cluster-4` **没有机会被提升**，始终是 slave。
- 更严重的是：数据节点没有开启 AOF/RDB，只持久化了 `nodes.conf`。旧 master 内存数据随 Pod 删除丢失，新 Pod 以同一 node ID 回来时槽位仍然归它，但 key 已经没了。
- 探针结果（[`08-cluster-failover-probe.json`](../assets/results/08-cluster-failover-probe.json)，GET `lab:key:3`，槽位 1898，持续 35s）：

| 指标 | 实测值 |
|---|---|
| 请求数 / 成功 / 错误 | 336 / 19 / 317 |
| 错误率 | **94.35%** |
| 错误分类 | `unexpected_value: 297`（GET 返回 nil，数据已丢）、`clusterdown: 16`、`connection_refused: 3`、`connection closed by server: 1`（样本中另见 connect timed out） |
| 首次错误 | 探针启动后 `1.929s`，`connection closed by server` |
| 数据结果 | 切换前写入的 `lab:key:3 = v-before-failover` 永久丢失，`GET` 一直返回 nil |

> 对比：Sentinel 方案下重启的数据 Pod 会被 Sentinel 强制改成 replica；而 Cluster 在“重启快于 node-timeout + 无数据持久化”的组合下，节点以原 ID 回归并继续服务空数据，故障被掩盖成了数据丢失。`cluster_state:ok` 也不会报警，因为 `cluster-require-full-coverage no` 且槽位始终被“认领”。

### 4.3 Cluster：PodFailure 20s——真正触发故障切换

为了验证 Cluster 的自动切换能力，追加 `PodChaos action: pod-failure`，让 `redis-cluster-0` 持续不可用 20s（大于 `cluster-node-timeout` 5s），清单见 [`../assets/manifests/chaos/04-podfailure-cluster-master.yaml`](../assets/manifests/chaos/04-podfailure-cluster-master.yaml)。

**时间线（[`08-cluster-podfailure-timeline.txt`](../assets/results/08-cluster-podfailure-timeline.txt)）**

| 时间 | 事件 |
|---|---|
| `08:05:51` | 应用 PodChaos pod-failure（duration 20s） |
| `08:05:57.65` | `cluster_slots_ok:10923`，`cluster_slots_pfail:5461`（`0-5460` 的 master `10.244.3.201` 被标记 `master,fail?`） |
| `08:05:58.78` | `cluster_slots_fail:5461`，原 master 标记 `master,fail` |
| `08:05:59.97` | `redis-cluster-4`（`10.244.4.56`）成为 master 并接管 `0-5460`，`cluster_slots_ok` 恢复 `16384` |
| `08:06:11` 起 | 故障结束后 `redis-cluster-0` 恢复，最终以 **slave of `10.244.4.56`** 回归 |

**探针结果**（[`08-cluster-podfailure-probe.json`](../assets/results/08-cluster-podfailure-probe.json)）：

| 指标 | 实测值 |
|---|---|
| 请求数 / 成功 / 错误 | 316 / 238 / 78 |
| 错误率 | **24.68%** |
| 错误分类 | `connection_refused: 77`、closed: 1 |
| 首次 / 最后错误 | `2.026s` / `9.820s`（中断窗口约 **7.8s**） |
| 数据结果 | `GET lab:key:3` 返回 `v-before-failover`，**数据保留** |

**切换后状态（[`08-cluster-podfailure-after.txt`](../assets/results/08-cluster-podfailure-after.txt)）**

```text
cluster_state:ok, cluster_slots_ok:16384, cluster_known_nodes:6, cluster_size:3
redis-cluster-0: role:slave  master_host:10.244.4.56  master_link_status:up
redis-cluster-4: role:master  (slots 0-5460)
redis-cluster-1: role:master  (slots 5461-10922)
redis-cluster-2: role:master  (slots 10923-16383)
```

**结论**：Cluster 能完成故障切换，但需要满足两个条件：故障持续超过 `cluster-node-timeout`（否则快速重启会抑制切换），并且**数据节点必须开持久化**（至少 AOF everysec 或 RDB；否则重启/切换期间可能丢数据）。此外 `cluster-require-full-coverage no` 时 `cluster_state` 在 failover 期间仍可能显示 `ok`，必须监控 `cluster_slots_pfail/fail`、`cluster_slots_ok` 并对每个槽位范围做真实读写探针。

---

## 5. Sentinel vs Cluster 对比

| 维度 | 主从 + Sentinel | Redis Cluster |
|---|---|---|
| 数据分片 | 无，单 master 承载全部写 | 16384 槽，3 master 水平扩展 |
| 写扩展 | 需业务分实例 | 原生支持 |
| 客户端 | 需 Sentinel 发现 + 重试（本实验用 FQDN 发现） | 需支持 MOVED/ASK 的 Cluster 客户端 |
| 多 key / 事务 / Lua | 单实例内自由使用 | 跨槽 key 的 MGET/MSET/事务/Lua 受限（需 hash tag） |
| 故障检测 | Sentinel `down-after=5s` + quorum 2 | 节点 gossip + `cluster-node-timeout=5s` |
| 实测切换耗时 | 约 7–8s 到 `switch-master`；探针错误率 10%（22/220） | PodFailure 下约 7.8s 探针中断；PodKill 快速重启时**不切换** |
| 数据安全 | 异步复制；本次实验未开 AOF/RDB（重启后空数据，被 Sentinel 改成 replica） | 同左；本次实验仅持久化 `nodes.conf`，PodKill 后该分片数据丢失（94.35% 探针失败） |
| Kubernetes 部署复杂度 | 3 数据 + 3 Sentinel + 模板/PVC/启动脚本 | 6 节点 + headless + announce-ip + nodes.conf PVC + init Job |
| 容量/运维 | 简单，适合中小缓存/会话/锁 | 复杂，适合大数据量、写扩展、可接受客户端改造 |
| 本实验适用建议 | 业务需要单实例语义、快速落地、数据量单机可承载 | 数据量/写吞吐单 master 撑不住，且客户端支持 Cluster 协议 |

**选型口诀**：

- 先问“单 master 内存和写入能不能撑 3 年？”能 → Sentinel 更简单，运维坑少；
- 单实例撑不住或必须水平扩展写 → Cluster，但要配套：**持久化、客户端重试/重定向、槽位监控、慢查询/大 key 治理**；
- 两者都不是“打开就高可用”：本次 Sentinel 暴露启动竞态，Cluster 暴露 PodKill 数据丢失，说明 HA 必须通过混沌实验验收。

---

## 6. 故障排查手册

| 现象 | 先看什么 | 解释 |
|---|---|---|
| Sentinel 客户端连到旧 master / 报 READONLY | `SENTINEL get-master-addr-by-name mymaster`、3 个 Sentinel 的 `SENTINEL master mymaster` | 客户端缓存了旧 master；确认 Sentinel 已 `switch-master`，客户端需在 READONLY/连接错误时刷新并重试 |
| Sentinel 有多个 master / 脑裂 | 各节点 `INFO replication`、Sentinel 日志 `+switch-master`、`+convert-to-slave` | 重启节点在切换完成前误以 master 启动；检查启动脚本是否等待 Sentinel 或持久化数据 |
| Sentinel `num-slaves` 比实际多 | `SENTINEL replicas mymaster` 中按 `runid` 去重 | IP/FQDN 同时被记录，不能只看 `num-slaves` |
| Cluster 写入报 `CLUSTERDOWN` / `MOVED` 连接 refused | `CLUSTER INFO` 的 `cluster_slots_ok/pfail/fail`、`CLUSTER NODES` | 槽位所在 master 不可用且 replica 尚未提升；检查 `cluster-node-timeout` 与副本状态 |
| Cluster 切了但数据丢了 | 节点 `CONFIG GET appendonly save`、`nodes.conf`、`INFO persistence` | 只持久化了集群拓扑没持久化数据；Redis 7 `save ""` + `appendonly no` 是纯内存 |
| Cluster `cluster_state:ok` 但部分 key 不通 | `CLUSTER INFO` 全字段 + 按槽位探针；`cluster-require-full-coverage` | `no` 时集群整体仍报 ok；必须监控 `cluster_slots_pfail/fail` 和分片探针 |
| Pod 重启后 node ID / slot 混乱 | PVC 中 `nodes.conf` 是否保留、Pod IP 与 `cluster-announce-ip` | 保留 node ID 有利于重连，但必须确保数据持久化和启动时序 |

---

## 7. 生产建议（针对本实验暴露的问题）

1. **数据持久化必须开**：Sentinel 和 Cluster 数据节点至少 `appendonly yes` + `appendfsync everysec`（或业务允许时 RDB）；只持久化 `sentinel.conf` / `nodes.conf` 不能保护数据。考虑 `min-replicas-to-write`/`min-replicas-max-lag` 限制异步复制下的写丢失窗口（会牺牲可用性，需要业务权衡）。
2. **消除重启启动竞态**：Sentinel 数据节点启动前等待 Sentinel 给出稳定 master，若自己不是 master 默默认 replica；不要依赖“查询失败就确定性当 master”。更稳妥的是使用成熟的 Redis Operator/Helm chart，并为其启动逻辑写测试。
3. **Cluster 超时与 Pod 重启时间匹配**：`cluster-node-timeout` 要小于故障检测目标，同时大于合理网络抖动；若使用 `pod-kill` 测试，确认 Pod 重启是否快于 timeout，不要用“Pod 起来了”代替“发生过 failover”。
4. **监控真实分片健康**：Sentinel 监控 `role/master_link_status/master_repl_offset`、`SENTINEL replicas`（按 runid 去重）；Cluster 监控 `cluster_slots_ok/pfail/fail`、`CLUSTER NODES` 每 master 的槽位覆盖、以及每 3 个槽位区间各一条周期性 SET/GET 探针。
5. **客户端要能处理故障语义**：连接失败/超时/READONLY/MOVED/ASK 分别处理；避免在 GET 成功但实际读到 replica 的情况下误判写路径正常。
6. **隔离与密码管理**：`requirepass`/`masterauth`/Sentinel 密码用 Secret（生产用 SealedSecret/ESO），不要把密码写进 ConfigMap 或日志；实验 namespace 用 ResourceQuota 限制爆炸半径。
7. **Chaos Mesh 可用性检查**：见 guide 03 的 NetworkChaos 失败记录——上线前先验证 chaos-daemon runtime 与节点容器运行时一致，否则 PodChaos 可用但 NetworkChaos 注入失败。

---

## 8. 资产索引

| 类型 | 路径 |
|---|---|
| 部署清单 | [`00-namespace.yaml`](../assets/manifests/00-namespace.yaml)、[`01-sentinel-stack.yaml`](../assets/manifests/01-sentinel-stack.yaml)、[`02-cluster-stack.yaml`](../assets/manifests/02-cluster-stack.yaml)、[`03-cache-lab-configmap.yaml`](../assets/manifests/03-cache-lab-configmap.yaml)、[`04-cache-lab.yaml`](../assets/manifests/04-cache-lab.yaml) |
| Chaos CR | [`chaos/01-podkill-sentinel-master.yaml`](../assets/manifests/chaos/01-podkill-sentinel-master.yaml)、[`chaos/03-podkill-cluster-master.yaml`](../assets/manifests/chaos/03-podkill-cluster-master.yaml)、[`chaos/04-podfailure-cluster-master.yaml`](../assets/manifests/chaos/04-podfailure-cluster-master.yaml)、[`chaos/02-network-delay-sentinel-master.yaml`](../assets/manifests/chaos/02-network-delay-sentinel-master.yaml)（未注入成功） |
| 现有 Redis 配置 | [`../assets/configs/existing-redis/`](../assets/configs/existing-redis/) |
| 基线/故障原始结果 | [`existing-redis-inventory.txt`](../assets/results/existing-redis-inventory.txt)、[`00-baseline-lab.txt`](../assets/results/00-baseline-lab.txt)、[`06-sentinel-failover-*.txt/json`](../assets/results/)、[`08-cluster-*.txt/json`](../assets/results/) |
| 复现脚本 | [`../scripts/deploy.sh`](../scripts/deploy.sh)、[`../scripts/run-sentinel-failover.sh`](../scripts/run-sentinel-failover.sh)、[`../scripts/run-cluster-failover.sh`](../scripts/run-cluster-failover.sh) |
| 过程记录 | [`../notes/2026-12-30-redis-ha-cache-chaos-lab.md`](../notes/2026-12-30-redis-ha-cache-chaos-lab.md) |
