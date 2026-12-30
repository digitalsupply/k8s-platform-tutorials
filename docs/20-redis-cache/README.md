# 20 · Redis 缓存与高可用实战：Sentinel / Cluster、三大缓存病、连接池与诊断

> 本章解决：以集群已有 Redis 为基线，在隔离的 `redis-lab` 里真实部署并对比 **主从+Sentinel** 与 **Redis Cluster**，用 **Chaos Mesh** 注入 Pod 故障，真实复现**缓存穿透/击穿/雪崩**、**连接池打满/超时**，并用 **INFO / SLOWLOG / `--bigkeys`** 完成一次从告警到定位的诊断演练。  
> **实验时间**：2026-12-30（UTC）；实验结束后 `redis-lab` 已清理，所有清单、脚本、原始输出保留在 `assets/` 与 `scripts/`。  
> **数字约定**：集群节点/版本等动态数字以 [current-state.md](../00-cluster-overview/assets/current-state.md) 为准；本章表格均为 2026-12-30 实验实测值。

---

## 本章知识地图

```text
Redis 缓存与高可用（第 20 章）
├─ guides/01 高可用对比：主从+Sentinel vs Redis Cluster
│    ├─ 既有 Redis 盘点（3 套单实例 standalone）
│    ├─ Sentinel 部署（3 数据 + 3 Sentinel、FQDN、PVC、quorum）
│    ├─ Cluster 部署（6 节点 3 主 3 从、16384 slots、announce-ip、nodes.conf）
│    ├─ Chaos Mesh PodKill / PodFailure 实测
│    └─ 重启竞态、临时脑裂、快速重启不切换、数据丢失
├─ guides/02 缓存三大病：穿透 / 击穿 / 雪崩
│    ├─ naive / 空值 / Bloom（并发回源窗口、误判率）
│    ├─ naive / mutex / logical expiration（热 key）
│    └─ 固定 TTL vs TTL 抖动（集中过期）
├─ guides/03 连接池与 Redis 诊断
│    ├─ 有界连接池 wait timeout vs socket timeout
│    ├─ NetworkChaos 注入失败（chaos-daemon runtime 不匹配）
│    ├─ CLIENT PAUSE 替代故障
│    └─ INFO / SLOWLOG / --bigkeys 排障三件套
└─ notes/2026-12-30-redis-ha-cache-chaos-lab.md（全过程事实记录）
```

---

## guides 教程索引

| guide | 主题 | 覆盖实测 |
|---|---|---|
| [01-redis-ha-sentinel-vs-cluster.md](guides/01-redis-ha-sentinel-vs-cluster.md) | 主从+Sentinel vs Redis Cluster：原理、K8s 部署配置、故障切换、客户端发现、生产选型 | 既有 Redis 盘点；Sentinel PodKill 切换 ~7–8s、探针错误率 10%；Cluster PodKill 未切换且丢数据（探针错误率 94.35%）、PodFailure 20s 切换成功（探针错误 24.68%，数据保留） |
| [02-cache-penetration-breakdown-avalanche.md](guides/02-cache-penetration-breakdown-avalanche.md) | 缓存穿透、击穿、雪崩原理、实验设计、结果分析、治理方案 | 穿透：naive 1000/1000 DB，Bloom 20000 随机请求仅 3 次 DB；击穿：naive 50 DB / mutex & logical 1 DB；雪崩：fixed 200 DB / jitter 31 DB |
| [03-pool-exhaustion-and-redis-diagnostics.md](guides/03-pool-exhaustion-and-redis-diagnostics.md) | 连接池打满/等待超时/socket 超时；INFO/SLOWLOG/--bigkeys 排障手册 | 500/500 baseline；`CLIENT PAUSE 1000` 致 135 个 503 wait timeout；`CLIENT PAUSE 2500` 致 5 个 socket timeout；SLOWLOG 抓到 EVAL 393.6ms / HGETALL 111.7ms / LRANGE 98.8ms；--bigkeys 扫 20,005 keys |

---

## 实时环境（2026-12-30 实验时）

| 项 | 值 |
|---|---|
| Kubernetes | `v1.35.9`，3 control-plane + 3 worker（`worker01/02/03`） |
| 容器运行时 | 全节点 `containerd://2.3.2` |
| Chaos Mesh | `2.7.0`（ArgoCD 托管 `platform-chaos-mesh`，selfHeal） |
| Redis 版本基线 | `7.4.12`（`redis:7.4-alpine`）；既有 `deeptutor` 同为 7.4.12，`argocd-redis` 为 8.6.4 |
| 实验 App | `python:3.12-alpine`（Python 3.12.14）+ ConfigMap 挂载纯标准库 RESP 客户端；CPU limit `2` |
| 隔离方式 | 独立 namespace `redis-lab`（ResourceQuota、Secret `redis-auth`、Pod 排除 control-plane）；实验后已整 ns 删除 |
| 存储（实验） | `nfs-sc`：Sentinel 节点/ Sentinel 各 64Mi，Cluster 节点各 128Mi |

**既有 Redis 基线**（只读，未改动；详见 [existing-redis-inventory.txt](assets/results/existing-redis-inventory.txt) 与 [existing Redis 配置备份](assets/configs/existing-redis/)）：

| 实例 | 镜像 / 版本 | 内存策略 | 持久化 | 架构 | 结论 |
|---|---|---|---|---|---|
| `deeptutor/redis` | `192.168.67.202:8443/deeptutor/redis:7.4-alpine` / 7.4.12 | `maxmemory 400mb`、`noeviction` | AOF `everysec` + RDB save，PVC 2Gi | 单实例 master，`connected_slaves:0` | 有持久化但无高可用 |
| `compassio/compassio-redis` | `redis:7-alpine` / 7.4.12 | `maxmemory 384mb`、`allkeys-lru` | `appendonly no`、默认 RDB、无 PVC | 单实例 master | 重启丢缓存、无高可用 |
| `argocd/argocd-redis` | `redis:8.6.4-alpine` / 8.6.4 | `maxmemory 0`、`noeviction` | `appendonly no`、`save ""` | 单实例 master，`requirepass` | 由 ArgoCD 自管，仍单点 |

---

## 重要踩坑速查

| # | 坑 | 实测现象 / 根因 | 详见 |
|---|---|---|---|
| 1 | 只持久化 Sentinel/Cluster 拓扑文件，不持久化数据 | Sentinel 重启节点以空数据临时当 master（`08:02:44` 才被 Sentinel 转 replica）；Cluster PodKill 快速重启后保留原 node ID 与槽位、数据却丢了，探针 94.35% 失败 | [guide 01](guides/01-redis-ha-sentinel-vs-cluster.md) §4 |
| 2 | Cluster `pod-kill` 重启快于 `cluster-node-timeout` | `redis-cluster-0` 约 2s 重启回来，replica `redis-cluster-4` 没机会提升；看似 `cluster_state:ok`，实际该分片数据已丢 | [guide 01](guides/01-redis-ha-sentinel-vs-cluster.md) §4.2 |
| 3 | `cluster-require-full-coverage no` 掩盖故障 | pfail/fail 期间 `cluster_state` 仍可能为 `ok`，必须监控 `cluster_slots_ok/pfail/fail` + 逐槽位探针 | [guide 01](guides/01-redis-ha-sentinel-vs-cluster.md) §4.3 |
| 4 | Sentinel 重启竞态与重复 replica 记录 | 重启 Pod 在 Sentinel 切换完成前问 Sentinel 得到旧 master FQDN，自己也是 master；`resolve-hostnames` 下同一 runid 同时出现 IP 与 FQDN 两个条目（`num-slaves=3`），要按 runid 去重 | [guide 01](guides/01-redis-ha-sentinel-vs-cluster.md) §4.1 |
| 5 | GET 探针 200 不代表写路径正常 | 旧节点临时以空 master 接受读写，GET miss 触发回源+SETEX 返回 200，随后转 replica 时写入丢失；必须用写探针/role 校验 | [guide 01](guides/01-redis-ha-sentinel-vs-cluster.md) §4.1 |
| 6 | 空值缓存挡不住并发穿透 | 同 key 并发 50：第一波仍 50 次 DB（50 个线程在首个 SETEX 前都 miss），第二波才归零；随机 key 需 Bloom/校验/限流 | [guide 02](guides/02-cache-penetration-breakdown-avalanche.md) §2 |
| 7 | Bloom 有构建与查询成本 | 2M bits/8 hash 构建 10 万 key 约 8s；同 key 查询 avg ~32ms，不如串行空值缓存（~0.8ms）；适合大量不同不存在 key | [guide 02](guides/02-cache-penetration-breakdown-avalanche.md) §2.3 |
| 8 | 互斥重建只保护 DB，不降等待 | 热 key 并发 50：mutex 把 DB 调用从 50 降到 1，但 49 个请求等锁+重建，p99 仍 186ms；logical 过期应用 avg 6.7ms 但有 stale read | [guide 02](guides/02-cache-penetration-breakdown-avalanche.md) §3 |
| 9 | TTL 抖动只是摊平不是消灭雪崩 | 200 key 固定 TTL 同时过期 → 200 次 DB；抖动后同一时刻只有 31 个过期，但其余 169 个会在 3s 内陆续过期 | [guide 02](guides/02-cache-penetration-breakdown-avalanche.md) §4 |
| 10 | `wait_timeout` 与 `socket_timeout` 是两回事 | 池打满/服务端阻塞：200ms wait timeout → 135 个 `No connection available.`；阻塞 2.5s > 1.5s socket timeout → 5 个 `Timeout reading from socket` | [guide 03](guides/03-pool-exhaustion-and-redis-diagnostics.md) §1 |
| 11 | SLOWLOG 没记录 ≠ 没问题 | 阈值 10ms：KEYS 20k keys 平均 9.606ms、ZRANGE 50k 9.758ms 都没进 SLOWLOG；但 HGETALL 111.7ms、LRANGE 98.8ms、Lua 393.6ms 进了，仍会阻塞单线程 | [guide 03](guides/03-pool-exhaustion-and-redis-diagnostics.md) §2.3 |
| 12 | Chaos Mesh 只验证了 PodChaos，NetworkChaos 不可用 | 节点 containerd 2.3.2，但 ArgoCD 托管 chaos-daemon 启动参数 `--runtime docker`，报 `expected docker:// but got container` / `unable to flush ip sets`；未改平台，改用 `CLIENT PAUSE` 并保留失败证据 | [guide 03](guides/03-pool-exhaustion-and-redis-diagnostics.md) §1.2 |

---

## 关键实测结果速览

| 主题 | 实验 | 关键数据 |
|---|---|---|
| Sentinel 高可用 | `PodChaos pod-kill redis-sentinel-0` | ~7–8s 完成 `+switch-master` 到 `redis-sentinel-1`；探针 220 请求 / 22 错（10.0%）；暴露重启竞态（重启节点临时为 master，约 32s 后才被转 replica） |
| Cluster 高可用 | `PodChaos pod-kill redis-cluster-0` | 约 2s 重启、保留原 node ID/槽位，**不触发切换**；仅持久化 `nodes.conf` 导致数据丢失，探针错误率 **94.35%** |
| Cluster 高可用 | `PodChaos pod-failure 20s redis-cluster-0` | ~9s 后 `redis-cluster-4` 接管 0-5460，数据保留，探针错误率 24.68%，中断窗口约 7.8s |
| 穿透 | naive / null / Bloom | naive 1000 请求 = 1000 DB；null 并发 50 第一波仍 50 DB；Bloom 20,000 随机请求 → 19,996 拒绝、3 次 DB |
| 击穿 | naive / mutex / logical | DB 调用 50 / 1 / 1；logical 应用 avg 6.73ms，mutex 客户端 p99 186.02ms |
| 雪崩 | fixed vs jitter TTL | DB 调用 200 / 31（-84.5%）；客户端 avg 58.74ms / 34.47ms |
| 连接池 | 5 连接、200ms wait、1.5s socket | baseline 500/500；`CLIENT PAUSE 1000` → 365/500、135 个 503 wait timeout；`CLIENT PAUSE 2500` → 5/20 socket timeout |
| 诊断 | seed + INFO + SLOWLOG + --bigkeys | 20,005 keys；SLOWLOG：EVAL 393.56ms、HGETALL 111.68ms、LRANGE 98.81ms；--bigkeys 命中 5 类大 key，宿主机耗时 2109ms |

---

## 复现路径与清理

> 所有操作只针对 `redis-lab` namespace；**不要**把示例密码、PVC 名或 FQDN 直接套到生产既有 Redis。

```bash
# 1) 部署（namespace + Sentinel 3+3 + Cluster 6 + cache-lab）
docs/20-redis-cache/scripts/deploy.sh

# 2) 先做连接池实验（direct pool 指向初始 master redis-sentinel-0，须在 Sentinel failover 前）
docs/20-redis-cache/scripts/run-pool-experiment.sh

# 3) 缓存三大病
docs/20-redis-cache/scripts/run-cache-experiments.sh

# 4) Sentinel PodKill（需 redis-sentinel-0 仍为 master）
docs/20-redis-cache/scripts/run-sentinel-failover.sh

# 5) Cluster 故障：kill 后 cluster-0 仍可能 master；failure 20s（见脚本说明）
docs/20-redis-cache/scripts/run-cluster-failover.sh kill
docs/20-redis-cache/scripts/run-cluster-failover.sh failure

# 6) 诊断（seed_bigkeys 会 FLUSHDB，只在隔离 lab 跑）
docs/20-redis-cache/scripts/run-diagnostics.sh

# 7) 清理整个实验 namespace（删除 PVC/Chaos CR，不影响既有 Redis 与 Chaos Mesh 平台）
docs/20-redis-cache/scripts/cleanup.sh --yes
```

- 脚本默认把新结果写到 `/tmp/opencode/...`，**不会覆盖**仓库 `assets/results/` 中的原始证据；
- 复现顺序很重要：池实验要在 Sentinel failover 前，`run-diagnostics.sh` 会清库且依赖当前 master；Cluster 的 kill/failure 原始实验是在新集群上先 kill（未切换，cluster-0 仍 master）再 failure 的；
- 所有脚本均可先读再用；原始采集命令与输出见各 guide 的“复现命令”和 `assets/results/`；
- 实验清理记录：[09-cleanup.txt](assets/results/09-cleanup.txt)（namespace 删除成功、既有三套 Redis 复核正常）。

---

## 资产索引

| 类型 | 路径 | 说明 |
|---|---|---|
| 部署清单 | [`assets/manifests/00-namespace.yaml`](assets/manifests/00-namespace.yaml) | Namespace、Secret `redis-auth`、ResourceQuota |
| | [`assets/manifests/01-sentinel-stack.yaml`](assets/manifests/01-sentinel-stack.yaml) | Sentinel 数据 StatefulSet（3）+ Sentinel StatefulSet（3）、headless/ClusterIP Service、启动脚本、sentinel.conf 模板 |
| | [`assets/manifests/02-cluster-stack.yaml`](assets/manifests/02-cluster-stack.yaml) | Cluster StatefulSet（6）+ init Job |
| | [`assets/manifests/03-cache-lab-configmap.yaml`](assets/manifests/03-cache-lab-configmap.yaml) | 与 `assets/app/*.py` 同步的代码 ConfigMap |
| | [`assets/manifests/04-cache-lab.yaml`](assets/manifests/04-cache-lab.yaml) | cache-lab Deployment/Service、环境变量、CPU limit 2 |
| Chaos CR | [`assets/manifests/chaos/01-podkill-sentinel-master.yaml`](assets/manifests/chaos/01-podkill-sentinel-master.yaml) | Sentinel master PodKill（已执行成功） |
| | [`assets/manifests/chaos/02-network-delay-sentinel-master.yaml`](assets/manifests/chaos/02-network-delay-sentinel-master.yaml) | NetworkChaos 300ms 延迟（因 chaos-daemon runtime 失败，未注入成功） |
| | [`assets/manifests/chaos/03-podkill-cluster-master.yaml`](assets/manifests/chaos/03-podkill-cluster-master.yaml) | Cluster master PodKill（已执行，未切换） |
| | [`assets/manifests/chaos/04-podfailure-cluster-master.yaml`](assets/manifests/chaos/04-podfailure-cluster-master.yaml) | Cluster master PodFailure 20s（已执行，触发切换） |
| App/压测代码 | [`assets/app/app.py`](assets/app/app.py)、[`loadgen.py`](assets/app/loadgen.py)、[`seed_bigkeys.py`](assets/app/seed_bigkeys.py)、[`cluster_probe.py`](assets/app/cluster_probe.py)、[`Dockerfile`](assets/app/Dockerfile) | 纯标准库 RESP 客户端、连接池、实验 HTTP 服务、压测/探针/造数脚本 |
| 既有 Redis 配置 | [`assets/configs/existing-redis/`](assets/configs/existing-redis/) | deeptutor / compassio / argocd Redis Deployment 与 PVC YAML 备份（只读） |
| 基线/清单结果 | [`existing-redis-inventory.txt`](assets/results/existing-redis-inventory.txt)、[`00-baseline-lab.txt`](assets/results/00-baseline-lab.txt)、[`09-existing-redis-after.txt`](assets/results/09-existing-redis-after.txt)、[`09-lab-final-state.txt`](assets/results/09-lab-final-state.txt)、[`09-cleanup.txt`](assets/results/09-cleanup.txt) | 盘点、部署基线、清理前后复核 |
| 穿透/热 key/雪崩结果 | [`assets/results/03-penetration-*.json`](assets/results/)、[`04-hot-*.json`](assets/results/)、[`04-avalanche-*.json`](assets/results/) | 原始 JSON（参数、来源分布、延迟分位、计数） |
| 连接池结果 | [`05-pool-baseline.json`](assets/results/05-pool-baseline.json)、[`05-pool-chaos-server-pause-1000.json`](assets/results/05-pool-chaos-server-pause-1000.json)、[`05-pool-recovery.json`](assets/results/05-pool-recovery.json)、[`05-pool-socket-timeout.json`](assets/results/05-pool-socket-timeout.json) | 池等待超时、恢复、socket 超时 |
| HA/Chaos 结果 | [`06-sentinel-failover-*.txt/json`](assets/results/)、[`08-cluster-failover-*`](assets/results/)、[`08-cluster-podfailure-*`](assets/results/)、[`06-networkchaos-injection-failure.txt`](assets/results/06-networkchaos-injection-failure.txt)、[`assets/results/chaos/`](assets/results/chaos/) | 故障前后状态、时间线、探针、Chaos CR 状态/失败证据 |
| 诊断结果 | [`07-diagnostics-seed.json`](assets/results/07-diagnostics-seed.json)、[`07-diagnostics-info.txt`](assets/results/07-diagnostics-info.txt)、[`07-diagnostics-slowlog.txt`](assets/results/07-diagnostics-slowlog.txt)、[`07-diagnostics-bigkeys.txt`](assets/results/07-diagnostics-bigkeys.txt) | INFO / SLOWLOG / --bigkeys 原始输出 |
| 复现脚本 | [`scripts/deploy.sh`](scripts/deploy.sh)、[`run-pool-experiment.sh`](scripts/run-pool-experiment.sh)、[`run-cache-experiments.sh`](scripts/run-cache-experiments.sh)、[`run-sentinel-failover.sh`](scripts/run-sentinel-failover.sh)、[`run-cluster-failover.sh`](scripts/run-cluster-failover.sh)、[`run-diagnostics.sh`](scripts/run-diagnostics.sh)、[`cleanup.sh`](scripts/cleanup.sh) | 部署/复现/清理 |
| 过程记录 | [`notes/2026-12-30-redis-ha-cache-chaos-lab.md`](notes/2026-12-30-redis-ha-cache-chaos-lab.md) | 当天全过程、失败记录、清理记录 |

---

## 局限与说明

1. **实验环境单次运行**：所有结果是一次实测快照（压测并发 20/50、固定随机种子）；不是 benchmark，只用于验证机制与相对差异。
2. **模拟 DB**：`cache-lab` 内的 DB 是固定 50ms/150ms 延迟的假 DB，用于把“是否回源”变成可观测计数；真实 DB 的抖动/连接池行为需在预发环境压测。
3. **NetworkChaos 未注入成功**：受集群 `chaos-daemon --runtime docker` 与 containerd 不匹配限制；PodChaos 通过 K8s API 删除/暂停 Pod 正常。失败证据与替代方案（`CLIENT PAUSE`）均保留，未改动平台 DaemonSet。
4. **Harbor 推送受限**：当时 Harbor 内置 Redis `MISCONF`，未构建/推送自定义镜像；使用官方 `python:3.12-alpine` + ConfigMap，因此 `assets/app/Dockerfile` 仅为可选方案。
5. **实验数据节点未开 AOF/RDB**：这是为暴露“只持久化拓扑不持久化数据”的问题而有意设置；生产部署必须开启合适的持久化与复制安全参数（见 guide 01 §7）。
6. **既有 Redis 未改动**：`redis-lab` 已整体删除；三套既有实例实验前后只读盘点见 [09-existing-redis-after.txt](assets/results/09-existing-redis-after.txt)。

---

## 相关章节

- [16 · 中间件与 OS：高频坑实战](../16-middleware-os/README.md) —— Redis 内存/THP/cgroup 等 OS 层问题；
- [09 · 生命周期与生产化](../09-incidents-and-readiness/README.md) —— Chaos Engineering 原则与故障演练方法论（guide 03）；
- [14 · Containers](../14-containers/README.md) —— containerd/CRI 与容器运行时排障（对应本次 chaos-daemon `--runtime docker` 与 containerd 不匹配问题）；
- [17 · SRE](../17-sre/README.md) —— SLI/SLO、告警与 Postmortem 方法。
